"""A computer's own local model, used by an agent (Sprint 18, phase 3d, ADR-065).

The call goes through the gateway like any other, with the adapter for the
program's own API. Only the way there differs: the computer's agent passes it
on (`/local/{program}/...`), as it does for a node-run provider (ADR-032). So
tools, answers bound to a schema and token counts work as with an account.

A model on another computer never means that tools run there: the computer that
runs the model and the one that runs the tools are chosen apart.
"""

import uuid
from dataclasses import dataclass, field
from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agenturl import InvalidAgentUrl, normalize_agent_url
from app.core.config import get_settings
from app.llm import catalog
from app.llm.adapters.base import LLMAdapter
from app.llm.errors import (
    AuthenticationError,
    ContextLengthError,
    InvalidRequestError,
    LLMError,
    LLMTimeoutError,
    NodeUnavailableError,
    PermissionDeniedError,
    ProviderUnavailableError,
    UnsupportedCapabilityError,
)
from app.llm.http import Connection
from app.llm.node_runtime import AGENT_TOKEN_HEADER, capabilities_of, node_policy
from app.llm.spec import ProviderKind
from app.llm.types import LLMCapabilities, LLMRequest, LLMResponse, ModelInfo
from app.models.node import Node, NodeStatus
from app.services import hardware, node_models

LOCAL_ONLY_HEADER = "X-Lycosa-Local-Only"
CAPABILITY = "local_chat"  # an agent from before phase 3d can't pass a call on


class NodeModelError(Exception):
    """Why that computer's model can't be used, in words for the user."""


@dataclass(frozen=True)
class NodeModel:
    """Stands where the gateway expects a provider account. It has none: there
    is no key, nothing to bill and no row to update."""

    node_id: uuid.UUID
    node_name: str
    program: str  # its label, such as "LM Studio"
    provider: str  # whose API it speaks, a provider of the catalog
    model: ModelInfo
    remote: bool  # the model can answer on somebody else's servers
    base_url: str
    token: str = field(repr=False)

    id: None = None
    billing: str = "local"

    @property
    def is_local(self) -> bool:
        return not self.remote

    @property
    def label(self) -> str:
        return f"{self.program} on {self.node_name}"


def _provider(program: dict) -> str:
    """The catalog's provider for a program: the kind it says it is, unless it
    is called another way (Ollama through its OpenAI address)."""
    api = program.get("api") or ("ollama" if program["name"] == "ollama" else "openai")
    if api == "ollama":
        return "ollama"
    kind = str(program.get("kind") or "")
    known = catalog.known(kind) and catalog.spec(kind).kind == ProviderKind.LOCAL
    return kind if known and kind != "ollama" else "openai_compatible"


def provider_of(node: Node, runtime: str | None) -> str:
    """The same for the program with this name on a computer."""
    for program in node_models.programs(node):
        if program["name"] == runtime:
            return _provider(program)
    return "ollama" if runtime in (None, "ollama") else "openai_compatible"


def _info(provider: str, chosen: node_models.InstalledModel) -> ModelInfo:
    return ModelInfo(
        provider=provider,
        id=chosen.name,
        display_name=chosen.name,
        capabilities=LLMCapabilities(
            chat=chosen.can_chat,
            tool_calling=chosen.can("tools"),
            vision=chosen.can("vision"),
            reasoning=chosen.can("thinking"),
        ),
    )


async def find(
    db: AsyncSession, node_id: uuid.UUID, model: str | None, runtime: str | None
) -> NodeModel:
    """That computer's model, ready to use. Blank: its default."""
    node = await db.get(Node, node_id)
    if node is None:
        raise NodeModelError("The computer that runs the model no longer exists. Choose another.")
    if node.status != NodeStatus.ONLINE or not node.agent_url or not node.agent_token:
        raise NodeModelError(
            f"{node.name} runs this agent's model, but it is offline. Start lycosa-agent there, "
            "or choose another model."
        )
    if capabilities_of(node).get(CAPABILITY) is not True:
        raise NodeModelError(
            f"The lycosa-agent on {node.name} is too old for agents to use its models. "
            "Install the new one there."
        )
    why = node_models.refusal(node, model or None, runtime)
    if why is not None:
        raise NodeModelError(why)
    machine = None if model else await hardware.machine_of(db, node)
    chosen = node_models.model_for(node, model or None, runtime, machine)
    assert chosen is not None  # refusal() says why there is none
    program = next(p for p in node_models.programs(node) if p["name"] == chosen.runtime)
    try:
        agent = normalize_agent_url(node.agent_url)
    except InvalidAgentUrl:
        raise NodeModelError(f"{node.name} registered an address that isn't valid.") from None
    provider = _provider(program)
    return NodeModel(
        node_id=node.id,
        node_name=node.name,
        program=chosen.label,
        provider=provider,
        model=_info(provider, chosen),
        remote=chosen.remote,
        base_url=f"{agent}/local/{quote(chosen.runtime, safe='')}",
        token=node.agent_token,
    )


def connection(target: NodeModel, *, private_only: bool = False) -> Connection:
    headers = {AGENT_TOKEN_HEADER: target.token}
    if private_only or not target.remote:
        headers[LOCAL_ONLY_HEADER] = "1"  # the agent refuses a model that leaves it
    return Connection(
        provider=target.provider,
        base_url=target.base_url,
        policy=node_policy(private_only=private_only),
        timeout=float(get_settings().node_model_timeout_seconds),
        headers=headers,
    )


# what a program answers when a model, or its settings, take no tools
_NO_TOOLS = {400, 422, 500, 501}


def _explained(exc: LLMError, target: NodeModel, request: LLMRequest) -> LLMError:
    """The same failure in words about that computer: there is no provider, key
    or quota here. None of them is worth sending the whole step again."""
    where = f"{target.program} on {target.node_name}"
    said: dict = {"provider": target.provider, "status": exc.status}
    match exc.refused_code:
        case "not_allowed":
            return PermissionDeniedError(
                f"The owner of {target.node_name} doesn't let Lycosa use {target.model.id}.", **said
            )
        case "leaves_computer":
            return PermissionDeniedError(
                f"{target.model.id} can answer on somebody else's servers, not only on "
                f"{target.node_name}. Choose a model that runs there.",
                **said,
            )
        case "unknown_model" | "unknown_runtime":
            return NodeUnavailableError(
                f"{where} doesn't have {target.model.id} now. Choose the model again.", **said
            )
        case "runtime_not_answering" | "runtime_error":
            return NodeUnavailableError(
                f"{where} isn't answering. Start it there, then try again.", **said
            )
        case "timeout":
            return _too_slow(target)
        case "too_large":
            return ContextLengthError(**said)
    tools_unknown = target.model.capabilities.tool_calling is None
    if request.tools and tools_unknown and exc.status in _NO_TOOLS:
        # it doesn't say whether it takes tools, and it didn't: ask for JSON instead
        return UnsupportedCapabilityError(provider=target.provider, status=exc.status)
    if isinstance(exc, LLMTimeoutError):
        return _too_slow(target)
    if isinstance(exc, AuthenticationError | PermissionDeniedError):
        return PermissionDeniedError(
            f"{where} refused the call. Start lycosa-agent there again; if {target.program} asks "
            "for a key, give it with --local-server.",
            **said,
        )
    if isinstance(exc, ProviderUnavailableError):
        if exc.status is None:
            return NodeUnavailableError(
                f"{target.node_name} stopped answering while its model worked. Check that it is "
                "on, on the same network, and that lycosa-agent runs there.",
                **said,
            )
        return NodeUnavailableError(
            f"{where} failed while it ran {target.model.id}. It may be out of memory: close other "
            "programs there, or choose a smaller model.",
            **said,
        )
    if type(exc) is InvalidRequestError:
        return InvalidRequestError(f"{where} refused the request for {target.model.id}.", **said)
    return exc


class _TooSlow(LLMTimeoutError):
    retryable = False  # the computer would only do the same work again


def _too_slow(target: NodeModel) -> LLMError:
    minutes = get_settings().node_model_timeout_seconds // 60
    limit = f"{minutes} minutes" if minutes > 1 else "the time limit"
    return _TooSlow(
        f"{target.model.id} on {target.node_name} didn't finish in {limit}. Choose a smaller "
        "model, or give the agent less to read.",
        provider=target.provider,
    )


async def generate(
    adapter: LLMAdapter, conn: Connection, request: LLMRequest, target: NodeModel
) -> LLMResponse:
    try:
        return await adapter.generate(conn, request)
    except LLMError as exc:
        raise _explained(exc, target, request) from None
