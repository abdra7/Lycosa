"""Writes the provider table of docs/SUPPORTED_MODELS.md from the catalog, so the
page can't say more than the app does (a test compares the two).

    python scripts/provider_matrix.py          (in backend/)
"""

from pathlib import Path

from app.llm import catalog
from app.llm.spec import ProviderGroup, ProviderSpec

PAGE = Path(__file__).parents[2] / "docs" / "SUPPORTED_MODELS.md"
START, END = "<!-- provider table: start -->", "<!-- provider table: end -->"
GROUPS = {
    ProviderGroup.CLOUD: "Cloud",
    ProviderGroup.PLANS: "Subscription plans",
    ProviderGroup.NETWORK: "On your computer or network",
}


def _agent(spec: ProviderSpec) -> str:
    caps = spec.capabilities
    if caps.tool_calling is True:
        return "own tool calls"
    if caps.tool_calling is False:
        return "through text"
    if caps.structured_output is True:
        return "tried first, else a fixed answer form"
    return "tried first, else through text"


def table() -> str:
    lines = []
    for group, title in GROUPS.items():
        lines += [f"\n### {title}\n", "| Provider | How an agent uses tools |", "|---|---|"]
        for spec in sorted(catalog.specs(), key=lambda s: s.display_name.lower()):
            if spec.group == group:
                lines.append(f"| {spec.display_name} | {_agent(spec)} |")
    return "\n".join(lines) + "\n"


def page(text: str) -> str:
    before, rest = text.split(START)
    return f"{before}{START}\n{table()}\n{END}{rest.split(END)[1]}"


if __name__ == "__main__":
    PAGE.write_text(page(PAGE.read_text(encoding="utf-8")), encoding="utf-8", newline="\n")
