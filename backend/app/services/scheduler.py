"""Capability- and load-aware node selection (SDD FR-5).

Returns an ordered candidate list; the orchestrator walks it for failover.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.agenturl import is_valid_agent_url
from app.core.config import get_settings
from app.models import Node, NodeStatus
from app.models.task import TaskType
from app.schemas.task import TaskCreate
from app.services import hardware, node_models
from app.services.classifier import preferred_roles
from app.services.llm_recommendation import _load_catalog
from app.services.node_link import unreachable_reason
from app.services.provider_registry import PROVIDERS


def _effective_role(node: Node) -> str | None:
    """Operator-assigned role wins; unassigned nodes fall back to the
    recommendation so a fresh fabric is schedulable out of the box."""
    return node.role or node.recommended_role


def _score(
    node: Node, role_rank: int, total_roles: int, model: str | None, runtime: str | None
) -> float:
    # role preference dominates; resources break ties; load penalizes
    score = float((total_roles - role_rank) * 100)
    score += min(node.ram_gb or 0, 128) / 128 * 10
    score += min(node.gpu_vram_gb or 0, 48) / 48 * 10
    if model is not None and node_models.find(node, model, runtime) is not None:
        score += 20
    metrics = node.metrics or {}
    score -= float(metrics.get("cpu_percent", 0)) / 10
    score -= float(metrics.get("ram_percent", 0)) / 10
    score -= float(metrics.get("running_tasks", 0)) * 5
    return score


async def rank_candidates(
    db: AsyncSession,
    task_type: TaskType,
    model: str | None = None,
    runtime: str | None = None,
    exclude: set[uuid.UUID] | None = None,
) -> list[Node]:
    """Online, dispatchable nodes whose role fits the task, best first."""
    roles = preferred_roles(task_type)
    exclude = exclude or set()

    online = (
        (
            await db.execute(
                select(Node).where(
                    Node.status == NodeStatus.ONLINE,
                    Node.agent_url.is_not(None),
                    Node.agent_token.is_not(None),
                )
            )
        )
        .scalars()
        .all()
    )

    scored: list[tuple[float, Node]] = []
    for node in online:
        if node.id in exclude:
            continue
        if not is_valid_agent_url(node.agent_url):
            continue  # rows stored before ADR-030 validation
        if unreachable_reason(node) is not None:
            continue  # online, but tasks can't reach it
        role = _effective_role(node)
        if role not in roles:
            continue
        scored.append((_score(node, roles.index(role), len(roles), model, runtime), node))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [node for _, node in scored]


@dataclass
class RoutingDecision:
    node: Node
    model: str
    provider: str
    score: float
    reasons: list[str]
    gpu_index: int | None = None
    cpu_only: bool = False
    runtime: str | None = None  # the node's program that runs the model

    def explain(self) -> dict:
        return {
            "selected_node": str(self.node.id),
            "model": self.model,
            "runtime": self.runtime,
            "provider": self.provider,
            "execution_mode": PROVIDERS[self.provider].execution_mode,
            "score": self.score,
            "reasons": self.reasons,
            "gpu_index": self.gpu_index,
            "cpu_only": self.cpu_only,
        }


async def route_candidates(
    db: AsyncSession,
    task_type: TaskType,
    body: TaskCreate,
    *,
    credentials_available: bool = False,
    refused: dict[uuid.UUID, str] | None = None,
) -> list[RoutingDecision]:
    """The computers that can run this task, best first. `refused` collects,
    for each computer whose role fits, why it can't."""
    refused = {} if refused is None else refused
    settings = get_settings()
    descriptor = PROVIDERS[body.provider]
    cloud = descriptor.execution_mode == "cloud"
    if cloud and (
        body.requires_privacy
        or not credentials_available
        or body.model not in settings.cloud_models
    ):
        return []
    nodes = await rank_candidates(db, task_type, model=body.model, runtime=body.model_runtime)
    decisions = []
    for node in nodes:
        runtime = None
        metrics = node.metrics or {}
        profile = node.hardware_profile or {}
        if node.last_heartbeat_at:
            last = (
                node.last_heartbeat_at.replace(tzinfo=UTC)
                if (node.last_heartbeat_at.tzinfo is None)
                else node.last_heartbeat_at
            )
            if (datetime.now(UTC) - last).total_seconds() > settings.heartbeat_timeout_seconds:
                refused[node.id] = f"{node.name} stopped reporting. Check its lycosa-agent."
                continue
        elif body.required_vram_mb is not None or cloud:
            continue
        if cloud:
            model = body.model
        else:
            wanted = body.model, body.model_runtime
            why = node_models.refusal(node, *wanted, private=body.requires_privacy)
            if why is not None:
                refused[node.id] = why
                continue
            machine = None if body.model else await hardware.machine_of(db, node)
            chosen = node_models.model_for(node, *wanted, machine=machine)
            model, runtime = chosen.name, chosen.runtime
        reasons = ["online dispatchable node", "CPU, RAM and active task load evaluated"]
        roles = preferred_roles(task_type)
        score = (len(roles) - roles.index(_effective_role(node))) * 100
        score -= float(metrics.get("cpu_percent", 0)) * 0.1
        reasons.append(f"compatible node role: {_effective_role(node)}")
        score -= float(metrics.get("ram_percent", 0)) * 0.2
        score -= float(metrics.get("running_tasks", 0)) * 10
        selected_gpu = None
        cpu_only = False
        if cloud:
            if (
                str(node.id) not in settings.cloud_allowed_node_ids
                or not node.agent_url.startswith("https://")
                or settings.cloud_node_origins.get(str(node.id)) != node.agent_url
                or not profile.get("extra", {}).get("cloud_execution_capability")
            ):
                continue
            reasons += [
                "cloud provider enabled with controller credential",
                "explicitly approved cloud node with HTTPS transport",
            ]
        else:
            reasons.append("model installed on node")
            if body.requires_privacy:
                reasons.append("privacy policy requires local execution")
            available_ram = metrics.get("ram_available_mb")
            entry = next((item for item in _load_catalog() if item["name"] == model), {})
            # The user's own limit refuses. The catalog's estimate only ranks:
            # memory in use is often another model, which its program unloads.
            limit = body.required_vram_mb
            required_vram = limit
            if required_vram is None and metrics.get("gpus") and entry:
                required_vram = int(entry["min_vram_gb"] * 1024)
                reasons.append("VRAM estimate from configured quantized model catalog")
            if body.required_ram_mb is not None and (
                available_ram is None or available_ram < body.required_ram_mb
            ):
                refused[node.id] = (
                    f"{node.name} doesn't have the {body.required_ram_mb} MB of free RAM "
                    "this task asks for."
                )
                continue
            candidates = []
            for gpu in metrics.get("gpus", []):
                total, used = gpu.get("memory_total_mb"), gpu.get("memory_used_mb")
                if not gpu.get("available", True) or total is None or used is None:
                    continue
                free = max(0, total - used)
                if required_vram is not None and free < (
                    required_vram + settings.routing_vram_safety_margin_mb
                ):
                    continue
                util = gpu.get("utilization_percent", gpu.get("util_percent"))
                gpu_score = free / total * 60 - (util if util is not None else 100) * 0.4
                candidates.append((gpu_score, gpu.get("index"), free))
            if required_vram is not None and len(candidates) != len(metrics.get("gpus", [])):
                # Ollama currently chooses placement itself. Do not claim a safe
                # assignment based on a different, idle GPU it might not use.
                candidates = []
            if candidates:
                choose = min if required_vram is not None else max
                gpu_score, selected_gpu, free = choose(candidates, key=lambda item: item[0])
                score += gpu_score
                reasons.append(f"GPU {selected_gpu} has {free:.0f} MiB free VRAM")
            elif required_vram is not None:
                required_ram = body.required_ram_mb or (
                    int(entry["min_ram_gb"] * 1024) if entry else None
                )
                if (
                    body.allow_cpu_fallback
                    and required_ram is not None
                    and available_ram is not None
                    and available_ram >= required_ram
                ):
                    cpu_only = True
                    reasons.append("explicit CPU fallback with sufficient available RAM")
                elif limit is not None:
                    refused[node.id] = (
                        f"{node.name} doesn't have the {limit} MB of free video memory "
                        "this task asks for."
                    )
                    continue
                else:
                    score -= 50
                    reasons.append("less free VRAM than the estimate; the node decides placement")
            else:
                reasons.append("GPU measurements unavailable or CPU fallback allowed")
        decisions.append(
            RoutingDecision(
                node, model, body.provider, score, reasons, selected_gpu, cpu_only, runtime
            )
        )
    return sorted(decisions, key=lambda decision: decision.score, reverse=True)
