"""Writes each recorded machine's v2 profile to backend/tests/fixtures/hw_v2,
so the controller's fit and ranking tests use exactly what the probes produce.

    python tests/export_hw_v2.py      (from agent/)

test_hw_probes.py fails when the exported copies drift from the probes.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lycosa_agent.hwprofile import collect_profile  # noqa: E402
from lycosa_agent.probes import FixtureEnv  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "hw"
EXPORT = Path(__file__).resolve().parents[2] / "backend" / "tests" / "fixtures" / "hw_v2"


def exported(name: str) -> dict:
    env = FixtureEnv.load(FIXTURES / f"{name}.json")
    profile = collect_profile("http://localhost:11434", env=env)
    profile["v2"]["collected_at"] = "2026-12-16T00:00:00+00:00"
    return profile


def main() -> None:
    EXPORT.mkdir(parents=True, exist_ok=True)
    for path in sorted(FIXTURES.glob("*.json")):
        text = json.dumps(exported(path.stem), indent=1, sort_keys=True) + "\n"
        (EXPORT / path.name).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
