import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select
from sqlalchemy.orm.attributes import flag_modified

from app.api.deps import DbDep, Principal, PrincipalDep, require_roles
from app.core.agenturl import InvalidAgentUrl, normalize_agent_url
from app.core.config import get_settings
from app.models import ApiKey
from app.models.node import NodeStatus
from app.models.user import ROLE_ADMIN, ROLE_NODE, ROLE_OPERATOR
from app.schemas.hardware import HardwareOverridesPut, NodeHardwareOut
from app.schemas.node import (
    HardwareProfile,
    HeartbeatRequest,
    HeartbeatResponse,
    ModelAbilitiesPut,
    ModelInstallRequest,
    ModelInstallResponse,
    ModelRescanResponse,
    NodeModelOut,
    NodeModelsOut,
    NodeOut,
    NodePatch,
    NodeRegisterRequest,
    NodeRuntimeOut,
    RuntimeInfo,
)
from app.services import hardware as hardware_service
from app.services import node as node_service
from app.services import node_link, node_models
from app.services.audit import audit
from app.services.llm_recommendation import (
    DEFAULT_CONTEXT,
    V2_CONTEXTS,
    V2_USE_CASES,
    ModelRecommendation,
    RecommendationsV2,
    program_advice,
    recommend_models,
    recommend_v2,
)
from app.services.model_fit import fit_of_file, machine_from
from app.services.node_link import NodeLinkError
from app.services.same_computer import tools_refusal

# Ollama pulls download multi-GB weights; give them room before giving up.
MODEL_PULL_TIMEOUT_SECONDS = 900.0
MODEL_RESCAN_TIMEOUT_SECONDS = 15.0
MAX_RESCANNED_MODELS = 500
MAX_RUNTIMES = 20
_RUNTIMES = TypeAdapter(list[RuntimeInfo])
# probing GPUs can run nvidia-smi / system_profiler on the node
HARDWARE_REFRESH_TIMEOUT_SECONDS = 30.0
MAX_HARDWARE_PROFILE_BYTES = 512 * 1024

router = APIRouter(prefix="/nodes", tags=["nodes"])

OperatorDep = Annotated[Principal, Depends(require_roles(ROLE_ADMIN, ROLE_OPERATOR))]
AdminDep = Annotated[Principal, Depends(require_roles(ROLE_ADMIN))]


def _client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _node_out(node) -> NodeOut:
    out = NodeOut.model_validate(node)
    out.has_model = node_models.has_model(node)
    if node.status == NodeStatus.ONLINE:
        out.unreachable = node_link.unreachable_reason(node)
    out.tools_refused = tools_refusal(node.name, node.agent_url)
    out.agent_version = node_link.agent_version(node)
    out.agent_outdated = node_link.agent_outdated(out.agent_version)
    return out


@router.post("/register", response_model=NodeOut, status_code=status.HTTP_201_CREATED)
async def register(
    body: NodeRegisterRequest,
    principal: PrincipalDep,
    request: Request,
    response: Response,
    db: DbDep,
) -> NodeOut:
    """Register this node with its hardware profile.

    Requires a node-role API key. A key already bound to a node re-registers
    (updates) that node and returns 200; an unbound key creates one (201).
    """
    if principal.type != "api_key" or principal.role != ROLE_NODE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Node registration requires a node-role API key",
        )
    node, created = await node_service.register_node(
        db, body, api_key_id=principal.id, ip_address=_client_ip(request)
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return _node_out(node)


@router.post("/heartbeat", response_model=HeartbeatResponse)
async def heartbeat(
    body: HeartbeatRequest, principal: PrincipalDep, db: DbDep
) -> HeartbeatResponse:
    """Agent liveness ping with current metrics. Requires a node API key
    that has already registered (is bound to a node)."""
    if principal.type != "api_key" or principal.role != ROLE_NODE:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Heartbeat requires a node-role API key",
        )
    api_key = (await db.execute(select(ApiKey).where(ApiKey.id == principal.id))).scalar_one()
    if api_key.node_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="API key is not bound to a node; register first",
        )
    node = await node_service.get_node(db, api_key.node_id)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    await node_service.record_heartbeat(db, node, body.metrics, api_key_id=principal.id)
    return HeartbeatResponse(
        heartbeat_interval_seconds=get_settings().agent_heartbeat_interval_seconds
    )


@router.get("", response_model=list[NodeOut])
async def list_nodes(
    db: DbDep,
    _principal: OperatorDep,
    status_filter: Annotated[NodeStatus | None, Query(alias="status")] = None,
) -> list[NodeOut]:
    """Node inventory, optionally filtered by status."""
    nodes = await node_service.list_nodes(db, status=status_filter)
    return [_node_out(n) for n in nodes]


@router.get("/{node_id}", response_model=NodeOut)
async def get_node(node_id: uuid.UUID, db: DbDep, _principal: OperatorDep) -> NodeOut:
    node = await node_service.get_node(db, node_id)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    return _node_out(node)


@router.get("/{node_id}/models", response_model=NodeModelsOut)
async def list_models(node_id: uuid.UUID, db: DbDep, _principal: OperatorDep) -> NodeModelsOut:
    """The models this computer can run, grouped by the program that runs
    them, with what each can do, and which one is used when none is named."""
    node = await _node_or_404(db, node_id)
    overrides = await hardware_service.list_overrides(db, node.id)
    machine = machine_from(hardware_service.effective_hardware(node, overrides))
    groups: dict[str, NodeRuntimeOut] = {
        r["name"]: NodeRuntimeOut(
            name=r["name"],
            version=r.get("version"),
            models=[],
            label=r["label"],
            answering=r["answering"],
            message=r["message"],
        )
        for r in node_models.programs(node)
    }
    for model in node_models.installed(node):
        size = model.info.get("size_bytes")
        groups[model.runtime].models.append(
            NodeModelOut(
                name=model.name,
                can_chat=model.can_chat,
                tools=model.can("tools"),
                vision=model.can("vision"),
                thinking=model.can("thinking"),
                remote=model.remote,
                size_gb=round(size / 1e9, 1) if size else None,
                context_length=model.info.get("context_length"),
                parameters=model.info.get("parameters"),
                quantization=model.info.get("quantization"),
                set_by_you=model.set_by_user,
                fit=fit_of_file(size, machine) if size and not model.remote else None,
            )
        )
    default = node.default_model
    blank = node_models.model_for(node)
    return NodeModelsOut(
        default_model=default,
        default_installed=bool(
            default and node_models.find(node, default["name"], default["runtime"])
        ),
        used_when_blank=blank.choice if blank else None,
        runtimes=list(groups.values()),
        limited=node_models.limited(node),
    )


@router.put("/{node_id}/models/abilities", response_model=NodeModelsOut)
async def put_model_abilities(
    node_id: uuid.UUID,
    body: ModelAbilitiesPut,
    principal: OperatorDep,
    request: Request,
    db: DbDep,
) -> NodeModelsOut:
    """Say what a model can do when the program that runs it doesn't. Lycosa
    never guesses it from the name. Audited."""
    node = await _node_or_404(db, node_id)
    model = node_models.find(node, body.name, body.runtime)
    if model is None:
        raise HTTPException(422, f"{node.name} doesn't have the model {body.name}.")
    if model.capabilities is not None and not model.set_by_user:
        raise HTTPException(422, f"{model.label} already says what {body.name} can do.")
    node_models.set_abilities(node, body.runtime, body.name, body.abilities)
    await audit(
        db,
        action="node.model.abilities",
        **principal.audit_actor(),
        resource_type="node",
        resource_id=str(node.id),
        detail={"model": f"{body.runtime}/{body.name}", "abilities": body.abilities},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(node)
    return await list_models(node_id, db, principal)


@router.get("/{node_id}/llm-recommendations", response_model=list[ModelRecommendation])
async def llm_recommendations(
    node_id: uuid.UUID, db: DbDep, principal: PrincipalDep
) -> list[ModelRecommendation]:
    """Which local LLMs this node's hardware can run, ranked: best runnable
    pick per use case first, with a human-readable reason for every entry.

    Operators/admins may inspect any node; a node-role key may read only its
    own node's recommendations (the agent's zero-config model setup)."""
    if principal.role == ROLE_NODE:
        api_key = (await db.execute(select(ApiKey).where(ApiKey.id == principal.id))).scalar_one()
        if api_key.node_id != node_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="A node key may only read its own node's recommendations",
            )
    elif principal.role not in (ROLE_ADMIN, ROLE_OPERATOR):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
    node = await node_service.get_node(db, node_id)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    return recommend_models(
        ram_gb=node.ram_gb,
        gpu_vram_gb=node.gpu_vram_gb,
        installed_models={m.name for m in node_models.installed(node)},
    )


@router.get("/{node_id}/recommendations", response_model=RecommendationsV2)
async def recommendations_v2(
    node_id: uuid.UUID,
    db: DbDep,
    _principal: OperatorDep,
    use_case: Annotated[str | None, Query(max_length=20)] = None,
    context: Annotated[int, Query()] = DEFAULT_CONTEXT,
) -> RecommendationsV2:
    """The best models for this computer (v2): each with a fit verdict, an
    estimated memory range, disk size, why, warnings and official links.
    Lycosa never downloads models; "Get it" opens the official page."""
    if use_case is not None and use_case not in V2_USE_CASES:
        raise HTTPException(status_code=422, detail=f"use_case must be one of {V2_USE_CASES}")
    if context not in V2_CONTEXTS:
        raise HTTPException(status_code=422, detail=f"context must be one of {V2_CONTEXTS}")
    node = await _node_or_404(db, node_id)
    overrides = await hardware_service.list_overrides(db, node.id)
    hardware = hardware_service.effective_hardware(node, overrides)
    return recommend_v2(
        hardware,
        context=context,
        use_case=use_case,
        programs=program_advice(node_models.programs(node)),
    )


async def _online_agent(db, node_id: uuid.UUID, action: str):
    """The node, or the HTTP error explaining why its agent can't be asked for
    `action`."""
    node = await node_service.get_node(db, node_id)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    if not node.agent_url or not node.agent_token:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Node has no agent exec API registered — run lycosa-agent on it first",
        )
    if node.status != NodeStatus.ONLINE:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Node is {node.status.value}; the agent must be online to {action}",
        )
    try:
        normalize_agent_url(node.agent_url)
    except InvalidAgentUrl as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Node's registered agent_url is not a valid origin; re-register the agent",
        ) from exc
    return node


def _agent_failed(exc: NodeLinkError) -> HTTPException:
    return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))


def _store_inventory(node, reported: list[RuntimeInfo], *, everything: bool = False) -> None:
    """Replace what these programs report, so recommendations and the scheduler
    see it immediately (not just at the next registration). `everything`: a
    program that isn't in the report is gone."""
    profile = dict(node.hardware_profile or {})
    new = {r.name: r.model_dump() for r in reported}
    runtimes = [new.pop(r.get("name"), r) for r in profile.get("runtimes", [])]
    names = {r.name for r in reported}
    if everything:
        runtimes = [r for r in runtimes if r.get("name") in names]
    profile["runtimes"] = runtimes + list(new.values())
    # the last heartbeat may be older than this answer
    health = {r.name: r.state in ("ready", "no_models") for r in reported if r.state}
    if health:
        kept = (node.metrics or {}).get("runtime_health") or {}
        node.metrics = {
            **(node.metrics or {}),
            "runtime_health": {k: v for k, v in kept.items() if k in names} | health,
        }
    ollama_now = next((r for r in reported if r.name == "ollama"), None)
    v2 = profile.get("v2")
    if isinstance(v2, dict) and ollama_now is not None and ollama_now.state != "not_answering":
        v2 = dict(v2)  # the v2 view the recommendations read (Sprint 17 Phase C)
        runtime = dict(v2.get("runtime") or {})
        ollama = dict(runtime.get("ollama") or {})
        ollama.update(models=ollama_now.models, installed=True, running=True)
        runtime["ollama"] = ollama
        v2["runtime"] = runtime
        profile["v2"] = v2
    node.hardware_profile = profile
    flag_modified(node, "hardware_profile")


async def _ask_models(node) -> list[RuntimeInfo]:
    """What the agent's model programs have now. Older agents know only a list
    of Ollama's model names."""
    options = {"answer_seconds": MODEL_RESCAN_TIMEOUT_SECONDS}
    try:
        answer = await node_link.call(node, "GET", "/runtimes", **options)
        raw = answer.get("runtimes") if isinstance(answer, dict) else None
    except NodeLinkError as exc:
        if exc.status != status.HTTP_404_NOT_FOUND:
            raise
        names = await node_link.call(node, "GET", "/models", **options)
        raw = [{"name": "ollama", "models": names}]
    try:
        runtimes = _RUNTIMES.validate_python(raw)
    except ValidationError:
        runtimes = None
    if (
        runtimes is None
        or len(runtimes) > MAX_RUNTIMES
        or sum(len(r.models) for r in runtimes) > MAX_RESCANNED_MODELS
        or not all(0 < len(m) <= 255 for r in runtimes for m in r.models)
    ):
        raise NodeLinkError("agent_error", f"Agent on {node.name!r} returned an invalid model list")
    for runtime in runtimes:
        runtime.models = list(dict.fromkeys(runtime.models))
    return runtimes


@router.post("/{node_id}/models/rescan", response_model=ModelRescanResponse)
async def rescan_models(
    node_id: uuid.UUID,
    principal: OperatorDep,
    request: Request,
    db: DbDep,
) -> ModelRescanResponse:
    """Re-read the models installed on the node (after the user downloaded one
    from its official page). Read-only on the node; audited."""
    node = await _online_agent(db, node_id, "rescan its models")
    try:
        runtimes = await _ask_models(node)
    except NodeLinkError as exc:
        raise _agent_failed(exc) from exc
    # an agent that tells the state of its programs tells of all of them
    _store_inventory(node, runtimes, everything=any(r.state for r in runtimes))
    programs = node_models.programs(node)
    usable = [p for p in programs if p["answering"] is not False]
    models = list(dict.fromkeys(m for p in usable for m in p["models"]))
    problems = [p["message"] for p in programs if p["message"]]
    await audit(
        db,
        action="node.models.rescan",
        **principal.audit_actor(),
        resource_type="node",
        resource_id=str(node.id),
        detail={"models": len(models)},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return ModelRescanResponse(models=models, problems=problems)


async def _node_or_404(db, node_id: uuid.UUID):
    node = await node_service.get_node(db, node_id)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    return node


@router.get("/{node_id}/hardware", response_model=NodeHardwareOut)
async def get_hardware(node_id: uuid.UUID, db: DbDep, _principal: OperatorDep) -> NodeHardwareOut:
    """What this computer has: every device with its memory, backend and how
    sure Lycosa is, plus the owner's corrections ("set by you")."""
    node = await _node_or_404(db, node_id)
    overrides = await hardware_service.list_overrides(db, node.id)
    return hardware_service.effective_hardware(node, overrides)


@router.post("/{node_id}/hardware/refresh", response_model=NodeHardwareOut)
async def refresh_hardware(
    node_id: uuid.UUID, principal: OperatorDep, request: Request, db: DbDep
) -> NodeHardwareOut:
    """Ask the node's agent to probe its hardware again (bypassing its
    10-minute cache) and store the result. Read-only on the node; audited."""
    node = await _online_agent(db, node_id, "refresh its hardware")
    try:
        response = await node_link.request(
            node,
            "GET",
            "/hardware",
            params={"refresh": "true"},
            answer_seconds=HARDWARE_REFRESH_TIMEOUT_SECONDS,
        )
    except NodeLinkError as exc:
        raise _agent_failed(exc) from exc
    if response.status_code == status.HTTP_404_NOT_FOUND:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This computer's agent is too old to refresh its hardware; update Lycosa on it",
        )
    if response.status_code != 200 or len(response.content) > MAX_HARDWARE_PROFILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Agent on {node.name!r} failed to report its hardware",
        )
    try:
        profile = HardwareProfile.model_validate(response.json())
    except (ValueError, ValidationError) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Agent on {node.name!r} returned an invalid hardware profile",
        ) from exc
    node_service.apply_profile(node, profile)
    flag_modified(node, "hardware_profile")
    await audit(
        db,
        action="node.hardware.refresh",
        **principal.audit_actor(),
        resource_type="node",
        resource_id=str(node.id),
        detail={"devices": len(profile.v2.gpus) if profile.v2 else len(profile.gpus)},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(node)
    overrides = await hardware_service.list_overrides(db, node.id)
    return hardware_service.effective_hardware(node, overrides)


@router.put("/{node_id}/hardware/overrides", response_model=NodeHardwareOut)
async def put_hardware_overrides(
    node_id: uuid.UUID,
    body: HardwareOverridesPut,
    principal: OperatorDep,
    request: Request,
    db: DbDep,
) -> NodeHardwareOut:
    """Correct what was detected: a device's memory, a device Lycosa missed,
    or system RAM. The body replaces the node's whole list; audited."""
    node = await _node_or_404(db, node_id)
    try:
        rows = await hardware_service.replace_overrides(
            db, node.id, body, principal.id if principal.type == "user" else None
        )
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    await audit(
        db,
        action="node.hardware.override",
        **principal.audit_actor(),
        resource_type="node",
        resource_id=str(node.id),
        detail={"overrides": [r.device_key for r in rows]},
        ip_address=_client_ip(request),
    )
    await db.commit()
    await db.refresh(node)
    overrides = await hardware_service.list_overrides(db, node.id)
    return hardware_service.effective_hardware(node, overrides)


@router.post("/{node_id}/models", response_model=ModelInstallResponse)
async def install_model(
    node_id: uuid.UUID,
    body: ModelInstallRequest,
    principal: OperatorDep,
    request: Request,
    db: DbDep,
) -> ModelInstallResponse:
    """Legacy one-click install: the agent pulls the model via Ollama. Off by
    default (NODE_MODEL_INSTALL_ENABLED); Lycosa links to the official download
    page and the user installs the model there (ADR-044). Audited."""
    if not get_settings().node_model_install_enabled:
        raise HTTPException(
            status_code=status.HTTP_410_GONE,
            detail="Lycosa no longer installs models. Open the model's official download "
            "page from its recommendation, install it, then rescan the node's models",
        )
    node = await _online_agent(db, node_id, "install a model")
    try:
        result = await node_link.call(
            node,
            "POST",
            "/models/pull",
            json={"model": body.model},
            answer_seconds=MODEL_PULL_TIMEOUT_SECONDS,
        )
    except NodeLinkError as exc:
        raise _agent_failed(exc) from exc
    if result.get("status") != "succeeded":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Agent could not pull {body.model!r}: {result.get('error', 'unknown error')}",
        )
    models = list(result.get("models", []))
    _store_inventory(node, [RuntimeInfo(name="ollama", models=models)])
    await audit(
        db,
        action="node.model.install",
        **principal.audit_actor(),
        resource_type="node",
        resource_id=str(node.id),
        detail={"model": body.model},
        ip_address=_client_ip(request),
    )
    await db.commit()
    return ModelInstallResponse(status="succeeded", models=models)


@router.patch("/{node_id}", response_model=NodeOut)
async def patch_node(
    node_id: uuid.UUID,
    patch: NodePatch,
    principal: OperatorDep,
    request: Request,
    db: DbDep,
) -> NodeOut:
    """Update a node's name, assigned role or default model. Audited."""
    node = await _node_or_404(db, node_id)
    if patch.default_model is not None:
        wanted = patch.default_model
        model = node_models.find(node, wanted.name, wanted.runtime)
        if model is None:
            raise HTTPException(422, f"{node.name} doesn't have the model {wanted.name}.")
        if model.can_chat is False:
            raise HTTPException(422, f"{wanted.name} can't answer prompts. Choose another model.")
    node = await node_service.patch_node(
        db, node, patch, **principal.audit_actor(), ip_address=_client_ip(request)
    )
    return _node_out(node)


@router.delete("/{node_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_node(
    node_id: uuid.UUID,
    principal: AdminDep,
    request: Request,
    db: DbDep,
) -> None:
    """Remove a node from the fabric (admin only). Destructive — the node's
    task-execution history goes with it — hence the admin gate. Audited."""
    node = await node_service.get_node(db, node_id)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    await node_service.delete_node(
        db, node, **principal.audit_actor(), ip_address=_client_ip(request)
    )
