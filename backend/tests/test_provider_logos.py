"""Every provider of the catalog has a logo on the Usage page (ADR-079), except the
user's own address: adding a provider without one fails here."""

import re
from pathlib import Path

from app.llm import catalog

DESKTOP = Path(__file__).parents[2] / "desktop-tauri"


def test_each_provider_has_its_logo():
    source = (DESKTOP / "src/components/ProviderIcon.tsx").read_text(encoding="utf-8")
    table = source.split("const LOGOS", 1)[1].split("};", 1)[0]
    logos = dict(re.findall(r'^  (\w+): "([\w-]+)",$', table, re.MULTILINE))
    assert set(logos) == {s.id for s in catalog.specs()} - {"openai_compatible"}
    files = {p.stem for p in (DESKTOP / "public/provider-logos").glob("*.png")}
    assert set(logos.values()) == files
