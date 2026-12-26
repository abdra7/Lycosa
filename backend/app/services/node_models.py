"""The models a computer's own programs can run (Sprint 18, phase 3).

What a model can do comes from the program that runs it. Unknown stays
unknown: older agents report only names, and nothing is guessed from a name.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.models import Node
from app.models.node import NodeStatus
from app.services.model_fit import Machine, fit_of_file

# programs an agent from before phase 3a reports by their id alone
_LABELS = {"ollama": "Ollama"}


@dataclass(frozen=True)
class InstalledModel:
    runtime: str  # the program that runs it, such as "ollama"
    name: str
    info: dict[str, Any]
    label: str = ""  # the program's name for people
    answering: bool | None = None  # whether that program answers now; None = not known

    @property
    def capabilities(self) -> list[str] | None:
        return self.info.get("capabilities") or None

    def can(self, capability: str) -> bool | None:
        known = self.capabilities
        return None if known is None else capability in known

    @property
    def can_chat(self) -> bool | None:
        return self.can("completion")

    @property
    def remote(self) -> bool:
        """It answers on somebody else's servers, not on this computer."""
        return bool(self.info.get("remote"))

    @property
    def set_by_user(self) -> bool:
        return bool(self.info.get("set_by_user"))

    @property
    def choice(self) -> dict[str, str]:
        return {"runtime": self.runtime, "name": self.name}


def programs(node: Node) -> list[dict[str, Any]]:
    """The programs that run models there, with `label`, `answering` and why
    one can't be used. A heartbeat is newer than the profile, so it wins."""
    health = (node.metrics or {}).get("runtime_health") or {}
    found = []
    for runtime in (node.hardware_profile or {}).get("runtimes", []):
        label = runtime.get("label") or _LABELS.get(runtime["name"]) or runtime["name"]
        state, message = runtime.get("state"), runtime.get("message")
        answering = health.get(runtime["name"])
        if answering is None and state is not None:
            answering = state in ("ready", "no_models")
        if answering:
            message = message if state == "no_models" else None
        elif answering is False and state in (None, "ready", "no_models", "not_answering"):
            message = f"{label} isn't answering. Start it there, then try again."
        found.append({**runtime, "label": label, "answering": answering, "message": message})
    return found


def _abilities_set(node: Node) -> dict[tuple[str, str], list[str]]:
    return {(a["runtime"], a["name"]): a["abilities"] for a in node.model_abilities or []}


def installed(node: Node) -> list[InstalledModel]:
    models = []
    said_by_user = _abilities_set(node)
    for runtime in programs(node):
        details = {d["name"]: d for d in runtime.get("details") or []}
        for name in runtime.get("models", []):
            known = said_by_user.get((runtime["name"], name))
            info = details.get(name, {})
            if known is not None and not info.get("capabilities"):
                # an empty list would read as "not known"
                details[name] = {**info, "capabilities": known or ["none"], "set_by_user": True}
        models += [
            InstalledModel(
                runtime["name"],
                name,
                details.get(name, {}),
                runtime["label"],
                runtime["answering"],
            )
            for name in runtime.get("models", [])
        ]
    return models


def find(node: Node, name: str, runtime: str | None = None) -> InstalledModel | None:
    """That model, from the program named, else from one that answers now."""
    found = [m for m in installed(node) if m.name == name and runtime in (None, m.runtime)]
    return min(found, key=lambda m: (m.answering is False, m.remote), default=None)


def model_for(
    node: Node,
    requested: str | None = None,
    runtime: str | None = None,
    machine: Machine | None = None,
) -> InstalledModel | None:
    """The requested model; when none is named, this computer's default, or
    else its first model that can chat, runs on the computer itself and whose
    program answers. With its `machine`, a model that doesn't fit its memory
    comes after the others (F-07); when none fits, the first is taken as ever."""
    if requested:
        return find(node, requested, runtime)
    if node.default_model:
        chosen = find(node, node.default_model["name"], node.default_model["runtime"])
        if chosen is not None and chosen.can_chat is not False:
            return chosen
    local = [m for m in installed(node) if not m.remote and m.can_chat is not False]
    return min(
        local,
        key=lambda m: (m.answering is False, not m.can_chat, _too_big(m, machine)),
        default=None,
    )


def _too_big(model: InstalledModel, machine: Machine | None) -> bool:
    """Whether the computer's page says that it doesn't fit; not known is no."""
    size = model.info.get("size_bytes")
    return bool(size) and machine is not None and fit_of_file(size, machine) == "no"


def has_model(node: Node) -> bool | None:
    """Whether a local model can answer there now; None when nobody can tell."""
    if node.status != NodeStatus.ONLINE or not node.agent_url:
        return None
    chosen = model_for(node)
    return chosen is not None and chosen.answering is not False


def set_abilities(node: Node, runtime: str, name: str, abilities: Sequence[str] | None) -> None:
    """Remember what the user says that model can do; None forgets it."""
    kept = [a for a in node.model_abilities or [] if (a["runtime"], a["name"]) != (runtime, name)]
    if abilities is not None:
        kept.append({"runtime": runtime, "name": name, "abilities": sorted(set(abilities))})
    node.model_abilities = kept or None


def _capability(node: Node, name: str) -> bool:
    extra = (node.hardware_profile or {}).get("extra") or {}
    capabilities = extra.get("agent_capabilities")
    return isinstance(capabilities, dict) and capabilities.get(name) is True


def limited(node: Node) -> bool:
    """Whether its owner lets Lycosa use only some of its models."""
    return _capability(node, "models_limited")


def _names_every_program(node: Node) -> bool:
    """Its agent also reports programs that are installed but closed (phase 3b),
    so an empty list means that there is none."""
    return _capability(node, "local_chat")


def _listed(names: list[str], most: int = 8) -> str:
    more = len(names) - most
    return ", ".join(names[:most]) + (f" and {more} more" if more > 0 else "")


def _not_answering(node: Node, label: str) -> str:
    return (
        f"{node.name} is online, but its {label} isn't answering. "
        f"Start {label} there, then try again."
    )


def refusal(
    node: Node, requested: str | None, runtime: str | None = None, *, private: bool = False
) -> str | None:
    """Why this computer can't answer with that model; None when it can."""
    models = installed(node)
    chosen = model_for(node, requested, runtime)
    if chosen is None and requested and runtime:
        elsewhere = find(node, requested)
        if elsewhere is not None:
            return (
                f"{node.name} has {requested}, but not in the program chosen for it. It is in "
                f"{elsewhere.label} now. Choose the model again."
            )
    if chosen is None:
        usable = [m.name for m in models if m.can_chat is not False]
        if requested and usable:
            if limited(node):
                return (
                    f"{node.name} doesn't have the model {requested}, or its owner doesn't let "
                    f"Lycosa use it. Lycosa may use: {_listed(usable)}."
                )
            return (
                f"{node.name} doesn't have the model {requested}. It has: {_listed(usable)}. "
                "If you just installed it, press Rescan models on this computer's page in Nodes."
            )
        # one stopped program must not look like a missing model
        stopped = [p for p in programs(node) if p["answering"] is False]
        health = (node.metrics or {}).get("runtime_health") or {}
        if not stopped and health.get("ollama") is False:
            if _names_every_program(node):
                return (
                    f"{node.name} has no program that runs models. Install one there, for example "
                    "Ollama or LM Studio. Its page in Nodes shows what fits."
                )
            return _not_answering(node, "Ollama")  # an older agent can't tell the two apart
        if stopped:
            told = next((p for p in stopped if p.get("state") not in (None, "not_answering")), None)
            if told is None:
                return _not_answering(node, stopped[0]["label"])
            return f"{node.name} has no model Lycosa can use now. {told['message']}"
        what = f"doesn't have the model {requested}, and it" if requested else ""
        return (
            f"{node.name} {what + ' ' if what else ''}has no local model that can answer. "
            "Install one there, then press Rescan models on its page in Nodes."
        )
    if chosen.can_chat is False:
        return f"{node.name} has {chosen.name}, but {chosen.name} can't answer prompts."
    if chosen.answering is False:
        why = next(p for p in programs(node) if p["name"] == chosen.runtime)
        if why.get("state") in ("needs_key", "wrong_key"):
            return f"{node.name} can't use {chosen.name} now. {why['message']}"
        return _not_answering(node, chosen.label)
    if private and chosen.remote:
        return (
            f"{node.name} has {chosen.name}, but your prompt would leave this computer: "
            "that model can run on somebody else's servers. Choose one that runs locally."
        )
    return None
