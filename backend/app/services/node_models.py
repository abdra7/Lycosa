"""The models a computer's own programs can run (Sprint 18, phase 3).

What a model can do comes from the program that runs it. Unknown stays
unknown: older agents report only names, and nothing is guessed from a name.
"""

from dataclasses import dataclass
from typing import Any

from app.models import Node


@dataclass(frozen=True)
class InstalledModel:
    runtime: str  # the program that runs it, such as "ollama"
    name: str
    info: dict[str, Any]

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
    def choice(self) -> dict[str, str]:
        return {"runtime": self.runtime, "name": self.name}


def installed(node: Node) -> list[InstalledModel]:
    models = []
    for runtime in (node.hardware_profile or {}).get("runtimes", []):
        details = {d["name"]: d for d in runtime.get("details") or []}
        models += [
            InstalledModel(runtime["name"], name, details.get(name, {}))
            for name in runtime.get("models", [])
        ]
    return models


def find(node: Node, name: str, runtime: str | None = None) -> InstalledModel | None:
    return next(
        (m for m in installed(node) if m.name == name and runtime in (None, m.runtime)), None
    )


def model_for(node: Node, requested: str | None = None) -> InstalledModel | None:
    """The requested model; when none is named, this computer's default, or
    else its first model that can chat and runs on the computer itself."""
    if requested:
        return find(node, requested)
    if node.default_model:
        chosen = find(node, node.default_model["name"], node.default_model["runtime"])
        if chosen is not None and chosen.can_chat is not False:
            return chosen
    local = [m for m in installed(node) if not m.remote and m.can_chat is not False]
    return next((m for m in local if m.can_chat), None) or next(iter(local), None)


def _listed(names: list[str], most: int = 8) -> str:
    more = len(names) - most
    return ", ".join(names[:most]) + (f" and {more} more" if more > 0 else "")


def refusal(node: Node, requested: str | None, *, private: bool = False) -> str | None:
    """Why this computer can't answer with that model; None when it can."""
    models = installed(node)
    chosen = model_for(node, requested)
    if chosen is None:
        usable = [m.name for m in models if m.can_chat is not False]
        if requested and usable:
            return (
                f"{node.name} doesn't have the model {requested}. It has: {_listed(usable)}. "
                "If you just installed it, press Rescan models on this computer's page in Nodes."
            )
        what = f"doesn't have the model {requested}, and it" if requested else ""
        return (
            f"{node.name} {what + ' ' if what else ''}has no local model that can answer. "
            "Install one there, then press Rescan models on its page in Nodes."
        )
    if chosen.can_chat is False:
        return f"{node.name} has {chosen.name}, but {chosen.name} can't answer prompts."
    if private and chosen.remote:
        return (
            f"{node.name} has {chosen.name}, but your prompt would leave this computer: "
            "that model runs on its maker's servers. Choose a model that runs locally."
        )
    return None
