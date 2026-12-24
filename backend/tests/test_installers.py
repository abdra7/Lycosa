"""Security audit 2026-10 (ADR-030): the controller installers generate their
env files themselves. .env.example is deliberately untracked, so depending on
it made every fresh-clone install abort and left operators on the
zero-config defaults; Grafana's login goes to its own file."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"


@pytest.mark.parametrize("name", ["install.sh", "install.ps1"])
def test_installer_needs_no_env_template(name: str) -> None:
    text = (SCRIPTS / name).read_text(encoding="utf-8")
    assert ".env.example" not in text
    assert "ENVIRONMENT=production" in text


@pytest.mark.parametrize("name", ["install.sh", "install.ps1"])
def test_installer_keeps_grafana_settings_out_of_root_env(name: str) -> None:
    text = (SCRIPTS / name).read_text(encoding="utf-8")
    assert ".env.grafana" in text
    root_env = text.split(".env.grafana")[0]
    assert "GF_SECURITY_ADMIN_PASSWORD=$(" not in root_env


@pytest.mark.parametrize("name", ["install-agent.sh", "install-agent.ps1"])
def test_agent_installer_takes_a_version_or_a_file_and_not_the_newest_code(name: str) -> None:
    """A computer gets the agent that fits its controller (Sprint 18, phase 6)."""
    text = (SCRIPTS / name).read_text(encoding="utf-8")
    assert "LYCOSA_AGENT_FILE" in text and "LYCOSA_AGENT_VERSION" in text
    assert re.search(r"archive/refs/tags/v\$VERSION\.zip", text, re.IGNORECASE)
    # the newest code only when it is asked for
    (at,) = [m.start() for m in re.finditer("archive/refs/heads/main.zip", text)]
    assert re.search(r"""(= |-eq )"main\"""", text[:at])


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize(
    ("setting", "said"),
    [
        ({"LYCOSA_AGENT_VERSION": "1; rm"}, "isn't a version"),
        ({"LYCOSA_AGENT_FILE": "/no/such.whl"}, "isn't a file"),
    ],
)
def test_agent_installer_stops_at_a_wrong_choice(setting: dict[str, str], said: str) -> None:
    done = subprocess.run(
        ["bash", str(SCRIPTS / "install-agent.sh")],
        env={**os.environ, **setting},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 1 and said in done.stderr
