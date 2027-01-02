"""Local execution API: the controller dispatches tasks here (Sprint 5).

Every request must carry the agent token this agent registered with
(X-Agent-Token) — see ADR-011.
"""

import asyncio
import hmac
import json
import shutil
from collections.abc import AsyncIterator, Callable
from typing import Annotated, Any, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from lycosa_agent.browser import BrowserError
from lycosa_agent.knowledge import GroundedRequest, GroundedResponse, answer, capabilities
from lycosa_agent.runtimes.base import LocalRuntimeAdapter
from lycosa_agent.runtimes.chat import ChatMessage, RuntimeRequest, SeeingMessage
from lycosa_agent.runtimes.claude_code import ClaudeCodeRuntime
from lycosa_agent.runtimes.local import LocalModels
from lycosa_agent.runtimes.ollama import token_usage
from lycosa_agent.runtimes.openai_compat import ServerError
from lycosa_agent.runtimes.passthrough import (
    MAX_BODY_BYTES,
    pass_on,
    read_body,
    unless_gone,
)
from lycosa_agent.runtimes.registry import provider_registry, with_model_details
from lycosa_agent.workspace.fs import FsError, PathRefused
from lycosa_agent.workspace.tools import ApprovalError, ToolInputError, ToolRunner

AGENT_TOKEN_HEADER = "X-Agent-Token"
# the Lycosa user a Claude subscription call is made for (ADR-032)
OWNER_HEADER = "X-Lycosa-Owner"
# why this agent itself refused a chat call, to tell it from the program's answer
REFUSED_HEADER = "X-Lycosa-Refused"
_REFUSED = {"bad_request": 400, "too_large": 413, "not_allowed": 403, "leaves_computer": 403}


class ExecuteRequest(BaseModel):
    model: str = Field(min_length=1)
    prompt: str = ""
    messages: list[ChatMessage] | None = None
    provider: Literal["ollama", "anthropic"] = "ollama"  # "ollama": a local model
    # the program that runs it, as named in the profile; older controllers
    # don't say (Sprint 18, phase 3a)
    runtime: str | None = Field(default=None, min_length=1, max_length=50)
    max_tokens: int = Field(default=4096, ge=1, le=16384)
    temperature: float = Field(default=0.2, ge=0, le=1)
    stream: Literal[False] = False
    tools: list = Field(default_factory=list, max_length=0)
    agent_loop: Literal[False] = False
    options: dict[str, Any] = {}


class ExecuteResponse(BaseModel):
    status: str  # succeeded | failed
    output: str | None = None
    error: str | None = None
    # token counts the runtime reported (prompt/completion/total); empty if none
    usage: dict[str, int] = Field(default_factory=dict)
    # what the model thought before it, when its program says it
    reasoning: str | None = None


class ClaudeCompleteRequest(BaseModel):
    # an alias (sonnet, opus, haiku, default) or a full model id; never a flag
    model: str = Field(default="default", pattern=r"^[a-z0-9][a-z0-9.\-]{0,63}$")
    # how much it thinks; None leaves it to Claude Code
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    messages: list[SeeingMessage] = Field(min_length=1, max_length=200)


def owner_matches(configured: str, presented: str | None) -> bool:
    if not configured or not presented:
        return False
    return hmac.compare_digest(
        presented.strip().casefold().encode(), configured.strip().casefold().encode()
    )


class ToolApproval(BaseModel):
    signature: str = Field(pattern=r"^[0-9a-f]{64}$")
    expires_at: int


class ToolCallRequest(BaseModel):
    call_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    tool: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    workspace: str = Field(min_length=1, max_length=1024)
    approval: ToolApproval | None = None
    # beside the agent's mouse in its browser; older controllers don't say it
    agent_name: str = Field(default="", max_length=200)
    # a talk with the voice assistant: the user wants to see what its browser does (F-68)
    watched: bool = False


class RollbackRequest(BaseModel):
    workspace: str = Field(min_length=1, max_length=1024)
    checkpoint_id: str = Field(pattern=r"^[0-9a-f]{32}$")


class CancelRequest(BaseModel):
    call_id: str = Field(min_length=1, max_length=200)


class WorkspaceRequest(BaseModel):
    workspace: str = Field(min_length=1, max_length=1024)


class LookRequest(BaseModel):
    """About a command that seems to read only, before it runs (F-21)."""

    workspace: str = Field(min_length=1, max_length=1024)
    folders: list[Annotated[str, Field(max_length=1024)]] = Field(min_length=1, max_length=20)
    paths: list[Annotated[str, Field(max_length=20_000)]] = Field(max_length=2_000)
    git: bool = False


class BrowserLookRequest(BaseModel):
    """What an action in an agent's browser would touch, before the user is asked."""

    call_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    tool: str = Field(min_length=1, max_length=64)
    arguments: dict[str, Any] = Field(default_factory=dict)
    workspace: str = Field(min_length=1, max_length=1024)


class WorktreeRequest(BaseModel):
    """An agent's own copy of a Git project (ADR-061)."""

    call_id: str = Field(pattern=r"^[A-Za-z0-9_.:-]{1,120}$")
    action: Literal["open", "save", "status", "merge", "remove"]
    workspace: str = Field(min_length=1, max_length=1024)
    agent: str = Field(pattern=r"^[0-9a-f-]{36}$")
    branch: str = Field(default="", max_length=200)
    builds_on: list[Annotated[str, Field(pattern=r"^[0-9a-f-]{36}$")]] = Field(
        default_factory=list, max_length=50
    )
    message: str = Field(default="Work of an agent", max_length=500)
    discard: bool = False
    approval: ToolApproval | None = None


class PullRequest(BaseModel):
    model: str = Field(min_length=1)


class PullResponse(BaseModel):
    status: str  # succeeded | failed
    models: list[str] = []  # inventory after the pull, on success
    error: str | None = None


def create_app(
    adapter: LocalRuntimeAdapter | LocalModels,
    token: str,
    *,
    cloud_enabled: bool = False,
    claude: ClaudeCodeRuntime | None = None,
    claude_owner: str = "",
    tools: ToolRunner | None = None,
    hardware: Callable[[bool], dict] | None = None,
) -> FastAPI:
    app = FastAPI(title="Lycosa Local Agent", docs_url=None, redoc_url=None)
    app.state.running_tasks = 0
    local = LocalModels.of(adapter)
    registry = provider_registry(local)
    rag_slots = asyncio.Semaphore(2)

    async def check_token(
        x_agent_token: Annotated[str | None, Header()] = None,
    ) -> None:
        if x_agent_token is None or not hmac.compare_digest(x_agent_token, token):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid agent token"
            )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    def unavailable(problem: ServerError) -> HTTPException:
        return HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            {"code": problem.code, "message": str(problem)},
        )

    @app.get("/models", dependencies=[Depends(check_token)])
    async def models() -> list[str]:
        """Model names only, for controllers older than 0.8."""
        try:
            return await local.list_models()
        except ServerError as exc:
            raise unavailable(exc) from None

    @app.get("/runtimes", dependencies=[Depends(check_token)])
    async def runtimes() -> dict[str, list[dict]]:
        """The programs that run models here, the state of each, and what each
        model can do."""
        await local.refresh()
        if not any(s.answering for s in local.servers):
            raise unavailable(local.problem())
        return {"runtimes": local.runtimes()}

    @app.get("/hardware", dependencies=[Depends(check_token)])
    async def hardware_profile(refresh: bool = False) -> dict:
        """This machine's hardware profile (v1 fields + v2), cached 10 minutes;
        `refresh=true` probes again (Sprint 17 Phase B)."""
        if hardware is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Hardware profile not available")
        return await with_model_details(await asyncio.to_thread(hardware, refresh), local)

    @app.get("/capabilities", dependencies=[Depends(check_token)])
    async def agent_capabilities() -> dict:
        return capabilities(
            files=tools is not None and bool(tools.workspaces),
            commands=tools is not None and tools.commands is not None,
            mcp=tools is not None and bool(tools.mcp_info()),
            browser=tools is not None and tools.browser_info()["available"],
        )

    @app.post("/rag/answer", response_model=GroundedResponse, dependencies=[Depends(check_token)])
    async def grounded_answer(body: GroundedRequest) -> GroundedResponse:
        if rag_slots.locked():
            raise HTTPException(429, "Grounded-answer capacity busy; retry later")
        async with rag_slots:
            app.state.running_tasks += 1
            try:
                return await answer(local, body)
            except TimeoutError:
                raise HTTPException(504, "Local grounded answer timed out") from None
            except Exception:
                raise HTTPException(
                    502, "Local grounded answer failed; check model/runtime"
                ) from None
            finally:
                app.state.running_tasks -= 1

    @app.get("/claude/status", dependencies=[Depends(check_token)])
    async def claude_status(
        x_lycosa_owner: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        """Claude subscription runtime state; never the Claude account's
        identity. owner_matches says whether the presented Lycosa user is the
        one this machine serves."""
        if claude is None:
            return {"enabled": False, "owner_matches": False}
        return {
            **await claude.status(),
            "owner_matches": owner_matches(claude_owner, x_lycosa_owner),
        }

    def claude_for(owner: str | None) -> ClaudeCodeRuntime:
        if claude is None:
            raise HTTPException(404, "The Claude subscription runtime is not enabled on this node")
        if not owner_matches(claude_owner, owner):
            raise HTTPException(403, "This node's Claude subscription serves a different user")
        return claude

    @app.get("/claude/models", dependencies=[Depends(check_token)])
    async def claude_models(
        x_lycosa_owner: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        """The models and effort levels that Claude Code offers here."""
        return await claude_for(x_lycosa_owner).models()

    @app.get("/claude/commands", dependencies=[Depends(check_token)])
    async def claude_commands(
        x_lycosa_owner: Annotated[str | None, Header()] = None,
    ) -> dict[str, Any]:
        """Claude Code's own commands that Lycosa offers here."""
        return {"commands": await claude_for(x_lycosa_owner).commands()}

    @app.post("/claude/commands/{name}", dependencies=[Depends(check_token)])
    async def claude_command(
        name: str, x_lycosa_owner: Annotated[str | None, Header()] = None
    ) -> dict[str, Any]:
        said = await claude_for(x_lycosa_owner).command(name)
        if said is None:
            raise HTTPException(404, "Claude Code on this computer doesn't have this command")
        return {"text": said}

    @app.post("/claude/complete", dependencies=[Depends(check_token)])
    async def claude_complete(
        body: ClaudeCompleteRequest,
        x_lycosa_owner: Annotated[str | None, Header()] = None,
    ) -> StreamingResponse:
        """Run one call on this machine's Claude Code; NDJSON events."""
        claude = claude_for(x_lycosa_owner)

        async def events() -> AsyncIterator[bytes]:
            app.state.running_tasks += 1
            try:
                async for event in claude.stream(body.messages, body.model, body.effort):
                    yield (json.dumps(event) + "\n").encode()
            finally:
                app.state.running_tasks -= 1

        return StreamingResponse(events(), media_type="application/x-ndjson")

    def require_tools() -> ToolRunner:
        if tools is None or not tools.workspaces:
            raise HTTPException(404, "Workspace tools are not enabled on this computer")
        return tools

    @app.get("/tools", dependencies=[Depends(check_token)])
    async def list_tools() -> dict[str, Any]:
        runner = require_tools()
        # an MCP server may take a moment to start
        tool_defs = await asyncio.to_thread(runner.tool_defs)
        return {
            "workspaces": sorted(runner.workspaces),
            "tools": tool_defs,
            "commands": runner.commands_info(),
            "mcp": runner.mcp_info(),
            "browser": runner.browser_info(),
            "worktrees": shutil.which("git") is not None,
        }

    @app.post("/tools/worktree", dependencies=[Depends(check_token)])
    async def worktree(body: WorktreeRequest) -> dict[str, Any]:
        runner = require_tools()
        arguments = {
            "open": {"branch": body.branch, "builds_on": body.builds_on},
            "save": {"message": body.message},
            "status": {},
            "merge": {"message": body.message},
            "remove": {"discard": body.discard},
        }[body.action]
        try:
            return await asyncio.to_thread(
                runner.worktree,
                body.action,
                call_id=body.call_id,
                workspace=body.workspace,
                agent=body.agent,
                arguments=arguments,
                approval=body.approval.model_dump() if body.approval else None,
            )
        except (ApprovalError, FsError, PathRefused) as exc:
            detail = {"code": exc.code, "message": str(exc)}
            raise HTTPException(status.HTTP_409_CONFLICT, detail) from None
        except OSError as exc:
            detail = {"code": "os_error", "message": exc.strerror or "file system error"}
            raise HTTPException(status.HTTP_409_CONFLICT, detail) from None

    @app.post("/tools/cancel", dependencies=[Depends(check_token)])
    async def cancel_tool(body: CancelRequest) -> dict[str, bool]:
        """Stop a running command or MCP call (the controller's Stop)."""
        runner = require_tools()
        return {"cancelled": await asyncio.to_thread(runner.cancel, body.call_id)}

    @app.post("/tools/look", dependencies=[Depends(check_token)])
    async def look(body: LookRequest) -> dict[str, list[str]]:
        runner = require_tools()
        try:
            return await asyncio.to_thread(
                runner.look, body.workspace, body.folders, body.paths, body.git
            )
        except (FsError, PathRefused, OSError, ValueError) as exc:
            raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from None

    @app.post("/tools/look-browser", dependencies=[Depends(check_token)])
    async def look_browser(body: BrowserLookRequest) -> dict[str, Any]:
        runner = require_tools()
        try:
            return await asyncio.to_thread(
                runner.look_browser, body.workspace, body.call_id, body.tool, body.arguments
            )
        except (BrowserError, ToolInputError, PathRefused) as exc:
            detail = {"code": getattr(exc, "code", "failed"), "message": str(exc)}
            raise HTTPException(status.HTTP_409_CONFLICT, detail) from None

    @app.post("/tools/background", dependencies=[Depends(check_token)])
    async def background_commands(body: WorkspaceRequest) -> dict[str, Any]:
        runner = require_tools()
        try:
            return {"tasks": await asyncio.to_thread(runner.background_tasks, body.workspace)}
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(404, str(exc)) from None

    @app.post("/tools/execute", dependencies=[Depends(check_token)])
    async def execute_tool(body: ToolCallRequest) -> dict[str, Any]:
        runner = require_tools()
        result = await asyncio.to_thread(
            runner.run,
            call_id=body.call_id,
            tool=body.tool,
            arguments=body.arguments,
            workspace=body.workspace,
            approval=body.approval.model_dump() if body.approval else None,
            agent_name=body.agent_name,
            watched=body.watched,
        )
        return result.public()

    @app.post("/tools/rollback", dependencies=[Depends(check_token)])
    async def rollback_tool(body: RollbackRequest) -> dict[str, Any]:
        runner = require_tools()
        try:
            return await asyncio.to_thread(runner.rollback, body.workspace, body.checkpoint_id)
        except Exception as exc:  # noqa: BLE001 — report, don't crash the agent
            raise HTTPException(409, f"Rollback failed: {getattr(exc, 'args', ['?'])[0]}") from None

    @app.post("/models/pull", response_model=PullResponse, dependencies=[Depends(check_token)])
    async def pull_model(body: PullRequest) -> PullResponse:
        """Download a model into the local runtime (controller-initiated)."""
        try:
            await local.pull_model(body.model)
            return PullResponse(status="succeeded", models=await local.list_models())
        except Exception as exc:  # noqa: BLE001 — report, don't crash the agent
            return PullResponse(status="failed", error=str(exc))

    async def chat(runtime: str, api: str, request: Request, local_only: bool) -> Response:
        """The controller's chat call, passed on to that program (phase 3d)."""
        app.state.running_tasks += 1
        try:
            raw = bytearray()
            async for chunk in request.stream():
                raw += chunk
                if len(raw) > MAX_BODY_BYTES:
                    break
            passed = await pass_on(
                local,
                runtime,
                api,
                read_body(bytes(raw)),
                local_only=local_only,
                gone=request.is_disconnected,
            )
        except ServerError as exc:
            app.state.running_tasks -= 1
            return JSONResponse(
                {"error": {"code": exc.code, "message": str(exc)}},
                _REFUSED.get(exc.code, status.HTTP_503_SERVICE_UNAVAILABLE),
                headers={REFUSED_HEADER: exc.code},
            )
        except BaseException:
            app.state.running_tasks -= 1
            raise
        if passed is None:
            app.state.running_tasks -= 1
            return Response(status_code=499)  # nobody is there to read it

        class Answer(StreamingResponse):
            async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
                try:
                    await super().__call__(scope, receive, send)
                finally:
                    app.state.running_tasks -= 1
                    await passed.close()

        return Answer(passed.chunks(), passed.status, media_type=passed.media_type)

    @app.post("/local/{runtime}/api/chat", dependencies=[Depends(check_token)])
    async def ollama_chat(
        runtime: str, request: Request, x_lycosa_local_only: Annotated[str, Header()] = ""
    ) -> Response:
        return await chat(runtime, "ollama", request, x_lycosa_local_only == "1")

    @app.post("/local/{runtime}/chat/completions", dependencies=[Depends(check_token)])
    async def openai_chat(
        runtime: str, request: Request, x_lycosa_local_only: Annotated[str, Header()] = ""
    ) -> Response:
        return await chat(runtime, "openai", request, x_lycosa_local_only == "1")

    @app.post("/execute", response_model=ExecuteResponse, dependencies=[Depends(check_token)])
    async def execute(
        body: ExecuteRequest,
        request: Request,
        x_provider_credential: Annotated[str | None, Header()] = None,
    ) -> Any:
        done = await unless_gone(run(body, x_provider_credential), request.is_disconnected)
        return done or Response(status_code=499)  # nobody is there to read it

    async def run(body: ExecuteRequest, x_provider_credential: str | None) -> ExecuteResponse:
        if body.provider != "ollama" and (not cloud_enabled or not x_provider_credential):
            raise HTTPException(403, "Cloud execution is not authorized")
        app.state.running_tasks += 1
        cloud = body.provider != "ollama"
        program = "The model program"
        reasoning: str | None = None
        try:
            runner: Any = registry[body.provider]
            if not cloud:
                server = await local.server_for(body.model, body.runtime)
                runner, program = server.adapter, server.label
            if body.messages is not None or cloud:
                request = RuntimeRequest(
                    model=body.model,
                    messages=body.messages or [ChatMessage(role="user", content=body.prompt)],
                    max_tokens=body.max_tokens,
                    temperature=body.temperature,
                )
                result = await runner.complete(request, x_provider_credential)
                output = result.output
                usage = token_usage(
                    result.usage.get("input_tokens", result.usage.get("prompt_tokens")),
                    result.usage.get("output_tokens", result.usage.get("completion_tokens")),
                )
            elif hasattr(runner, "generate_with_usage"):
                output, usage, reasoning = await runner.generate_with_usage(
                    body.model, body.prompt, body.options
                )
            else:
                output, usage = await runner.generate(body.model, body.prompt, body.options), {}
        except Exception as exc:  # noqa: BLE001 — report, don't crash the agent
            return ExecuteResponse(
                status="failed",
                error="Cloud provider request failed"
                if cloud
                # some of httpx's errors have no text
                else str(exc) or f"{program} gave no answer ({type(exc).__name__}).",
            )
        finally:
            app.state.running_tasks -= 1
            x_provider_credential = None
        return ExecuteResponse(status="succeeded", output=output, usage=usage, reasoning=reasoning)

    return app
