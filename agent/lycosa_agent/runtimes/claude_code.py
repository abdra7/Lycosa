"""Claude subscription runtime: runs the node owner's own, unmodified Claude
Code CLI in headless mode (ADR-032).

Anthropic lets an end user sign in to the unmodified Claude Code binary with
their own Claude plan and have a platform run it. It does not let a
third-party app offer Claude.ai login or collect, store or pass on Claude
credentials. So this runtime:

- never signs in and never reads a token: sign-in is `claude auth login`,
  Anthropic's own flow, run by the user on this machine; only
  `claude auth status` is read, and only its non-identifying fields
- serves a single Lycosa user, the one the machine's owner configured
  (the executor enforces it), so one person's plan is never shared
- runs every call as a plain model call: safe mode (no CLAUDE.md, hooks,
  plugins, skills or MCP servers), no tools, no saved session, an empty
  temporary working directory, the prompt on stdin
- marks what an agent's next step sends again, so it is read from the cache
- asks Claude Code which models and effort levels it offers (ADR-069), without
  a prompt, so nothing of the plan is used
"""

import asyncio
import contextlib
import json
import logging
import math
import os
import re
import shutil
import sys
import tempfile
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from lycosa_agent.runtimes.chat import ChatMessage, ImagePart

logger = logging.getLogger("lycosa.agent.claude")

EFFORTS = ("low", "medium", "high", "xhigh", "max")  # what --effort takes
DEFAULT_SYSTEM_PROMPT = "You are a helpful assistant."
# Claude Code still tells the model about its (empty, temporary) working
# directory; without this the model talks about it (Sprint 14 live QA)
# Lycosa's agent may describe its own workspace tools above (prompt-JSON,
# Sprint 17 §13): the note must not contradict them
SCOPE_NOTE = (
    "You are answering through Lycosa. Claude Code's own tools are turned off, "
    "and you reach the user's files only through Lycosa tools described above, "
    "if any, in exactly the format given there. Ignore the working directory "
    "and environment details and do not mention them."
)
# an API key in the environment would make Claude Code bill the API instead
# of the user's plan; the user's own sign-in is what this runtime runs on
STRIPPED_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")
# every run: no customizations, no tools, nothing saved
LOCKED_DOWN = ("--safe-mode", "--tools", "", "--strict-mcp-config", "--no-session-persistence")
MAX_OUTPUT_CHARS = 2_000_000
STDOUT_LINE_LIMIT = 16 * 1024 * 1024
STDERR_KEEP_BYTES = 4096
STATUS_TIMEOUT_SECONDS = 20.0
# the commands of Claude Code that Lycosa offers under "/" (ADR-091). Each was tried with the
# switches above: it does something, asks no model and uses nothing of the plan. One that this
# Claude Code doesn't name itself isn't offered
COMMANDS = ("usage",)
MAX_COMMAND_CHARS = 8000
_MAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Told to think hard, a model can take minutes. A little under the controller's
# own limit for such a call, so that this side ends it and says why.
THINKS_LONG = ("high", "xhigh", "max")
THINKING_TIMEOUT_SECONDS = 580.0

ERROR_MESSAGES = {
    "not_installed": "Claude Code is not installed on this node",
    "not_signed_in": "Claude Code on this node is not signed in; run `claude auth login` there",
    "usage_limit": "The Claude plan's usage limit is reached; try again after it resets",
    "model_unavailable": "This model is not available on the node's Claude plan",
    "timeout": "Claude Code did not finish in time",
    "output_too_large": "Claude Code's answer exceeded the size limit",
    "failed": "Claude Code failed on this node; check its installation and sign-in",
}

_PLAN_PATTERN = re.compile(r"^[a-z0-9_]{1,20}$")
_VERSION_PATTERN = re.compile(r"\d+\.\d+\.\d+")
_MODEL_PATTERN = re.compile(r"^[a-z0-9][a-z0-9.\-]{0,63}$")
_STOP_REASONS = {"end_turn": "stop", "stop_sequence": "stop", "max_tokens": "length"}


def _install_folders() -> list[Path]:
    """Where the official installers put `claude`. An app that starts with the
    computer often has a PATH without these."""
    folders = [Path.home() / ".local" / "bin"]  # Anthropic's own installer
    if sys.platform == "win32":
        for name, rest in (("LOCALAPPDATA", "Microsoft/WinGet/Links"), ("APPDATA", "npm")):
            if os.environ.get(name):
                folders.append(Path(os.environ[name]) / rest)
    else:
        folders += [Path("/opt/homebrew/bin"), Path("/usr/local/bin")]
    return folders


class ClaudeRuntimeError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(ERROR_MESSAGES[code])


def classify_failure(text: str, status: Any = None) -> str:
    """Map a failed run (result text and API status) to a public error code.
    The raw text is only inspected, never returned."""
    lowered = text.lower()
    if status in (401, 403) or any(
        s in lowered for s in ("login", "logged in", "authenticat", "oauth", "credential")
    ):
        return "not_signed_in"
    if status == 429 or any(s in lowered for s in ("usage limit", "rate limit", "limit reached")):
        return "usage_limit"
    if status == 404 or (
        "model" in lowered
        and any(s in lowered for s in ("not found", "not available", "invalid", "not supported"))
    ):
        return "model_unavailable"
    return "failed"


def _blocks(message: ChatMessage, before: str = "", after: str = "") -> list[dict[str, Any]]:
    """A message as Claude Code takes it. A picture is a block between those of the text,
    with exactly the bytes that came (ADR-080)."""
    if isinstance(message.content, str):
        return [{"type": "text", "text": f"{before}{message.content}{after}"}]
    blocks: list[dict[str, Any]] = []
    text = before
    for part in message.content:
        if isinstance(part, ImagePart):
            if text:
                blocks.append({"type": "text", "text": text})
            source = {"type": "base64", "media_type": part.media_type, "data": part.data}
            blocks.append({"type": "image", "source": source})
            text = ""
        else:
            text += part.text
    if text + after:
        blocks.append({"type": "text", "text": text + after})
    return blocks


def render_prompt(messages: list[ChatMessage]) -> tuple[str, list[dict[str, Any]]]:
    """(system prompt, the blocks of the one prompt). Claude Code takes one prompt
    per run, so a multi-turn conversation is passed as a transcript.

    Each message is a block of its own and the last one is marked: an agent sends
    its whole conversation again at every step, and what stands before a mark is
    read from Anthropic's cache the next time, for a tenth of the price. Claude
    Code's own mark comes after the name of the temporary folder, which changes
    with every run, so with that one alone nothing was ever found again (F-40)."""
    given = "\n\n".join(m.content for m in messages if m.role == "system").strip()
    system = f"{given or DEFAULT_SYSTEM_PROMPT}\n\n{SCOPE_NOTE}"
    turns = [m for m in messages if m.role != "system"]
    if len(turns) == 1 and turns[0].role == "user":
        return system, _blocks(turns[0])
    intro = "Below is the conversation so far. Reply to the last user message as the assistant."
    blocks: list[dict[str, Any]] = [{"type": "text", "text": intro}]
    for m in turns:
        blocks += _blocks(m, f"\n<{m.role}>\n", f"\n</{m.role}>")
    blocks[-1]["cache_control"] = {"type": "ephemeral"}
    return system, blocks


def _dollars(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) and value >= 0 else None


def _written(used: Any) -> int:
    return _count(used.get("outputTokens")) if isinstance(used, dict) else 0


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else 0


def _plan_usage(info: Any) -> dict[str, Any] | None:
    """The non-identifying part of a rate_limit_event: per-window utilization."""
    if not isinstance(info, dict):
        return None
    windows: dict[str, dict[str, float | int | None]] = {}
    for name, window in (info.get("unifiedWindows") or {}).items():
        if not (isinstance(name, str) and _PLAN_PATTERN.match(name) and isinstance(window, dict)):
            continue
        utilization = window.get("utilization")
        resets_at = window.get("resetsAt")
        windows[name] = {
            "utilization": float(utilization)
            if isinstance(utilization, (int, float)) and not isinstance(utilization, bool)
            else None,
            "resets_at": resets_at if isinstance(resets_at, int) else None,
        }
    status = info.get("status")
    return {
        "status": status if isinstance(status, str) and _PLAN_PATTERN.match(status) else None,
        "windows": windows,
    }


class ClaudeCodeRuntime:
    name = "claude_subscription"

    def __init__(
        self,
        binary: str = "claude",
        *,
        timeout_seconds: float = 300.0,
        max_concurrency: int = 1,
        command: list[str] | None = None,
    ) -> None:
        self._binary = binary
        self._command_override = command  # tests run a fake CLI through the interpreter
        self._timeout = timeout_seconds
        self._slots = asyncio.Semaphore(max(1, max_concurrency))
        self.last_plan_usage: dict[str, Any] | None = None
        self.marks = True  # False once this Claude Code answered only without ours

    def _command(self) -> list[str]:
        if self._command_override is not None:
            return list(self._command_override)
        path = shutil.which(self._binary) or shutil.which(
            self._binary, path=os.pathsep.join(str(f) for f in _install_folders())
        )
        if path is None:
            raise ClaudeRuntimeError("not_installed")
        return [path]

    @staticmethod
    def _env() -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in STRIPPED_ENV}
        env["NO_COLOR"] = "1"
        return env

    async def _run_quick(self, args: list[str]) -> str:
        process = await asyncio.create_subprocess_exec(
            *self._command(),
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=self._env(),
        )
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), STATUS_TIMEOUT_SECONDS)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise ClaudeRuntimeError("timeout") from None
        return stdout.decode("utf-8", errors="replace")

    async def status(self) -> dict[str, Any]:
        """Installed / version / signed in / plan type. Never the account's
        email, organization or any token."""
        result: dict[str, Any] = {
            "enabled": True,
            "installed": False,
            "version": None,
            "signed_in": False,
            "auth_method": "none",
            "plan": None,
            "plan_usage": self.last_plan_usage,
        }
        try:
            version = _VERSION_PATTERN.search(await self._run_quick(["--version"]))
            result["installed"] = True
            result["version"] = version.group(0) if version else None
            raw = await self._run_quick(["auth", "status", "--json"])
        except ClaudeRuntimeError:
            return result
        except OSError:
            return result
        try:
            auth = json.loads(raw)
        except ValueError:
            return result
        if not isinstance(auth, dict):
            return result
        result["signed_in"] = auth.get("loggedIn") is True
        method = str(auth.get("authMethod") or "").lower()
        if not result["signed_in"]:
            result["auth_method"] = "none"
        elif method == "claude.ai":
            result["auth_method"] = "subscription"
        elif "key" in method or "console" in method:
            result["auth_method"] = "api_key"
        else:
            result["auth_method"] = "other"
        plan = auth.get("subscriptionType")
        if isinstance(plan, str) and _PLAN_PATTERN.match(plan.lower()):
            result["plan"] = plan.lower()
        return result

    async def models(self) -> dict[str, Any]:
        """The models that Claude Code offers for this sign-in, each with its
        effort levels, and the plan. Empty when it doesn't say.

        This is the question that Anthropic's Agent SDK asks for its
        `supportedModels()`. Its answer also names the account; only the
        fields below are ever read."""
        status, answer = await asyncio.gather(self.status(), self._initialize())
        models = []
        for item in answer.get("models") or []:
            if not isinstance(item, dict):
                continue
            name, resolved = item.get("value"), item.get("resolvedModel")
            if not (isinstance(name, str) and _MODEL_PATTERN.match(name)):
                continue
            offered = item.get("supportedEffortLevels")
            models.append(
                {
                    "id": name,
                    "resolved": resolved
                    if isinstance(resolved, str) and _MODEL_PATTERN.match(resolved)
                    else None,
                    "efforts": [e for e in EFFORTS if isinstance(offered, list) and e in offered],
                    "credits": "usage credits" in str(item.get("description")).lower(),
                }
            )
        return {"plan": status["plan"], "models": models}

    async def _initialize(self) -> dict[str, Any]:
        """Claude Code's description of itself. No prompt is sent."""
        question = {
            "type": "control_request",
            "request_id": "models",
            "request": {"subtype": "initialize"},
        }
        outer = (await self._until("control_response", question)).get("response")
        inner = outer.get("response") if isinstance(outer, dict) else None
        return inner if isinstance(inner, dict) else {}

    async def commands(self) -> list[dict[str, str]]:
        """Those of `COMMANDS` that this Claude Code has."""
        found = []
        for item in (await self._initialize()).get("commands") or []:
            if isinstance(item, dict) and item.get("name") in COMMANDS:
                about = item.get("description")
                about = about[:200] if isinstance(about, str) else ""
                found.append({"name": item["name"], "description": about})
        return found

    async def command(self, name: str) -> str | None:
        """What one of them says. None: this Claude Code doesn't have it."""
        if name not in [c["name"] for c in await self.commands()]:
            return None
        said = {"type": "user", "message": {"role": "user", "content": f"/{name}"}}
        async with self._slots:
            answer = (await self._until("result", said)).get("result")
        return _MAIL.sub("…", answer)[:MAX_COMMAND_CHARS] if isinstance(answer, str) else None

    async def _until(self, kind: str, message: dict[str, Any]) -> dict[str, Any]:
        """Say one thing to a new Claude Code, and get its first event of this kind."""
        try:
            process = await asyncio.create_subprocess_exec(
                *self._command(),
                "-p",
                *LOCKED_DOWN,
                "--input-format",
                "stream-json",
                "--output-format",
                "stream-json",
                "--verbose",
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=self._env(),
                limit=STDOUT_LINE_LIMIT,
            )
        except (OSError, ClaudeRuntimeError):
            return {}
        assert process.stdin is not None and process.stdout is not None
        try:
            async with asyncio.timeout(STATUS_TIMEOUT_SECONDS):
                process.stdin.write((json.dumps(message) + "\n").encode())
                await process.stdin.drain()
                while line := await process.stdout.readline():
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(event, dict) and event.get("type") == kind:
                        return event
        except (TimeoutError, OSError, ValueError):
            pass
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()
        return {}

    async def stream(
        self, messages: list[ChatMessage], model: str, effort: str | None = None
    ) -> AsyncIterator[dict[str, Any]]:
        """Run one call and yield normalized events: start, text, reasoning,
        usage, finish, or a single error event."""
        try:
            command = self._command()
        except ClaudeRuntimeError as exc:
            yield _error(exc.code)
            return
        async with self._slots:
            with tempfile.TemporaryDirectory(prefix="chat-", ignore_cleanup_errors=True) as workdir:
                async for event in self._run(command, workdir, messages, model, effort):
                    yield event

    async def _run(
        self,
        command: list[str],
        workdir: str,
        messages: list[ChatMessage],
        model: str,
        effort: str | None,
    ) -> AsyncIterator[dict[str, Any]]:
        """The call, and once more without our mark if that is what was refused:
        then an agent pays more for its steps, but it goes on (F-41)."""
        system, blocks = render_prompt(messages)
        marked = "cache_control" in blocks[-1]
        if marked and self.marks:
            begun = False
            once = self._once(command, workdir, system, blocks, model, effort)
            async with contextlib.aclosing(once) as events:
                async for event in events:
                    if event["type"] == "error" and event["code"] == "failed" and not begun:
                        break
                    begun = begun or event["type"] in ("text", "reasoning")
                    yield event
                else:
                    return
            logger.warning("claude refused a step with a mark for the cache; asking without it")
        blocks[-1].pop("cache_control", None)
        async for event in self._once(command, workdir, system, blocks, model, effort):
            if marked and event["type"] == "finish":
                self.marks = False
            yield event

    async def _once(
        self,
        command: list[str],
        workdir: str,
        system: str,
        blocks: list[dict[str, Any]],
        model: str,
        effort: str | None,
    ) -> AsyncIterator[dict[str, Any]]:
        said = {"type": "user", "message": {"role": "user", "content": blocks}}
        prompt = json.dumps(said, ensure_ascii=False) + "\n"
        system_file = Path(workdir) / "system-prompt.txt"
        system_file.write_text(system, encoding="utf-8")
        argv = [
            *command,
            "-p",
            *LOCKED_DOWN,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--verbose",
            "--include-partial-messages",
            "--system-prompt-file",
            str(system_file),
        ]
        if model != "default":
            argv += ["--model", model]
        env = self._env()
        # On a plan Claude Code marks its own parts for an hour. Ours is for five
        # minutes, and Anthropic refuses a longer one after a shorter one
        env["FORCE_PROMPT_CACHING_5M"] = "1"
        if effort is not None:
            argv += ["--effort", effort]
            env.pop("CLAUDE_CODE_EFFORT_LEVEL", None)  # it would win over the choice
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=workdir,
                env=env,
                limit=STDOUT_LINE_LIMIT,
            )
        except OSError:
            yield _error("not_installed")
            return
        stderr_task = asyncio.create_task(self._drain_stderr(process))
        try:
            limit = self._timeout
            if effort in THINKS_LONG:
                limit = max(limit, THINKING_TIMEOUT_SECONDS)
            async for event in self._events(process, prompt, limit):
                yield event
        finally:
            if process.returncode is None:
                process.kill()
            await process.wait()
            stderr_tail = await stderr_task
            if process.returncode not in (0, None) and stderr_tail:
                # stays on this machine's log; never forwarded to the controller
                logger.warning("claude exited %s: %s", process.returncode, stderr_tail)

    @staticmethod
    async def _drain_stderr(process: asyncio.subprocess.Process) -> str:
        assert process.stderr is not None
        kept = bytearray()
        while chunk := await process.stderr.read(4096):
            if len(kept) < STDERR_KEEP_BYTES:
                kept.extend(chunk[: STDERR_KEEP_BYTES - len(kept)])
        return kept.decode("utf-8", errors="replace").strip()

    async def _events(
        self, process: asyncio.subprocess.Process, prompt: str, limit: float
    ) -> AsyncIterator[dict[str, Any]]:
        assert process.stdin is not None and process.stdout is not None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + limit
        try:
            process.stdin.write(prompt.encode("utf-8"))
            await process.stdin.drain()
            process.stdin.close()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the CLI exited early; its exit is reported below
        emitted = 0
        seen_text = False
        model: str | None = None
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                yield _error("timeout")
                return
            try:
                line = await asyncio.wait_for(process.stdout.readline(), remaining)
            except TimeoutError:
                yield _error("timeout")
                return
            except ValueError:  # a single line beyond STDOUT_LINE_LIMIT
                yield _error("output_too_large")
                return
            if not line:
                break
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "system" and event.get("subtype") == "init":
                if isinstance(event.get("model"), str):
                    model = event["model"][:100]
                    yield {"type": "start", "model": model}
            elif kind == "stream_event":
                delta = (event.get("event") or {}).get("delta") or {}
                text = None
                if delta.get("type") == "text_delta":
                    text, out_type = delta.get("text"), "text"
                elif delta.get("type") == "thinking_delta":
                    text, out_type = delta.get("thinking"), "reasoning"
                if isinstance(text, str) and text:
                    emitted += len(text)
                    if emitted > MAX_OUTPUT_CHARS:
                        yield _error("output_too_large")
                        return
                    seen_text = seen_text or out_type == "text"
                    yield {"type": out_type, "text": text}
            elif kind == "rate_limit_event":
                usage = _plan_usage(event.get("rate_limit_info"))
                if usage is not None:
                    self.last_plan_usage = usage
            elif kind == "result":
                for out in self._result_events(event, seen_text, model):
                    yield out
                return
        yield _error("failed")  # the CLI ended without a result

    @staticmethod
    def _result_events(
        event: dict[str, Any], seen_text: bool, model: str | None
    ) -> list[dict[str, Any]]:
        result_text = event.get("result") if isinstance(event.get("result"), str) else ""
        if event.get("is_error") or event.get("subtype") != "success":
            # stays on this machine's log; never forwarded to the controller
            logger.warning("claude answered with an error: %s", result_text[:300])
            return [_error(classify_failure(result_text, event.get("api_error_status")))]
        out: list[dict[str, Any]] = []
        if not seen_text and result_text:
            out.append({"type": "text", "text": result_text[:MAX_OUTPUT_CHARS]})
        usage = event.get("usage") if isinstance(event.get("usage"), dict) else {}
        out.append(
            {
                "type": "usage",
                "input_tokens": _count(usage.get("input_tokens"))
                + _count(usage.get("cache_creation_input_tokens"))
                + _count(usage.get("cache_read_input_tokens")),
                "cached_tokens": _count(usage.get("cache_read_input_tokens")),
                "cache_write_tokens": _count(usage.get("cache_creation_input_tokens")),
                # what the same tokens cost with an API key, as Claude Code says it;
                # on a plan nobody pays it
                "list_cost_usd": _dollars(event.get("total_cost_usd")),
                "output_tokens": _count(usage.get("output_tokens")),
            }
        )
        model_usage = event.get("modelUsage")
        if isinstance(model_usage, dict) and model_usage:
            # a small model can help beside it: the one that wrote the answer counts
            name = max(model_usage, key=lambda m: _written(model_usage[m]))
            if isinstance(name, str):
                model = name[:100]
        out.append(
            {
                "type": "finish",
                "reason": _STOP_REASONS.get(str(event.get("stop_reason")), "other"),
                "model": model,
            }
        )
        return out


def _error(code: str) -> dict[str, Any]:
    return {"type": "error", "code": code, "message": ERROR_MESSAGES[code]}
