"""Flags, saved settings, `check`, recovery, and one version everywhere."""

import json
import os
import re
import stat
import subprocess
import tomllib
from pathlib import Path

import pytest

import lycosa_agent
from lycosa_agent import main, settings_file
from lycosa_agent.config import AgentSettings
from tests.fake_controller import GOOD_KEY, FakeController

pytestmark = pytest.mark.usefixtures("quick_agent")
REMOVED = (409, "conflict", "API key is not bound to a node; register first")
ROOT = Path(__file__).resolve().parents[2]


def test_a_restart_needs_no_retyping(run_cli, tmp_path):
    folder = tmp_path / "lab"
    folder.mkdir()
    with FakeController() as controller:
        controller.after = (1, *REMOVED)
        first = ["--controller-url", controller.url, "--api-key", GOOD_KEY, "--name", "studio"]
        assert run_cli("run", *first, "--workspace", str(folder)) == 40
        controller.heartbeats = 0
        assert run_cli("run") == 40
        assert [r["name"] for r in controller.registrations] == ["studio", "studio"]
        assert all(
            r["hardware_profile"]["extra"]["agent_capabilities"]["filesystem_access"]
            for r in controller.registrations
        )


def test_nothing_is_saved_when_the_controller_refuses_or_the_user_says_so(run_cli, tmp_path):
    saved = tmp_path / "settings.json"
    with FakeController(key="lyc_ffffffff_" + "B" * 43) as controller:
        run_cli("run", "--controller-url", controller.url, "--api-key", GOOD_KEY)
        assert not saved.exists()
        controller.key, controller.after = GOOD_KEY, (0, *REMOVED)
        flags = ("--controller-url", controller.url, "--api-key", GOOD_KEY)
        run_cli("run", *flags, "--no-save")
    assert not saved.exists()


def test_environment_variables_are_not_copied_to_the_file(run_cli, monkeypatch, tmp_path):
    monkeypatch.setenv("LYCOSA_API_KEY", GOOD_KEY)
    with FakeController() as controller:
        controller.after = (0, *REMOVED)
        run_cli("run", "--controller-url", controller.url)
    assert json.loads((tmp_path / "settings.json").read_text()) == {
        "controller_url": controller.url
    }


def test_the_file_is_readable_by_this_user_only(tmp_path):
    path = settings_file.save({"api_key": GOOD_KEY})
    assert path == tmp_path / "settings.json"
    if os.name != "nt":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        return
    listed = subprocess.run(["icacls", str(path)], capture_output=True, text=True).stdout
    entries = [line for line in listed.replace(str(path), "").splitlines() if ":(" in line]
    # one account, nothing inherited
    assert len(entries) == 1 and "(I)" not in entries[0], listed
    assert path.read_text()  # and that account is this one


def test_flags_win_over_the_environment_which_wins_over_the_file(monkeypatch):
    settings_file.save(
        {"node_name": "file", "exec_host": "127.0.0.9", "controller_url": "http://f"}
    )
    monkeypatch.setenv("LYCOSA_NODE_NAME", "environment")
    settings = AgentSettings(controller_url="http://flag", _env_file=None)
    assert settings.controller_url == "http://flag"
    assert settings.node_name == "environment"
    monkeypatch.delenv("LYCOSA_EXEC_HOST")
    assert AgentSettings(_env_file=None).exec_host == "127.0.0.9"


@pytest.mark.parametrize("content", ["{not json", "[1, 2]"])
def test_a_broken_file_is_one_message(run_cli, tmp_path, capsys, content):
    (tmp_path / "settings.json").write_text(content)
    assert run_cli("run") == 51
    err = capsys.readouterr().err
    assert "settings.json" in err and "Traceback" not in err


def test_a_bad_setting_never_prints_the_key(run_cli, monkeypatch, capsys):
    monkeypatch.setenv("LYCOSA_EXEC_PORT", GOOD_KEY)
    assert run_cli("run", "--api-key", GOOD_KEY) == 51
    err = capsys.readouterr().err
    assert "exec_port" in err and GOOD_KEY not in err


def test_settings_are_shown_without_the_key(run_cli, capsys):
    settings_file.save({"api_key": GOOD_KEY, "node_name": "studio"})
    assert run_cli("settings") == 0
    out = capsys.readouterr().out
    assert "studio" in out and "56 characters" in out and GOOD_KEY not in out


def test_check_changes_nothing(run_cli, capsys, tmp_path):
    with FakeController() as controller:
        assert run_cli("check", "--controller-url", controller.url, "--api-key", GOOD_KEY) == 0
        assert {path for _, path in controller.requests} == {"/healthz", "/api/v1/me"}
        controller.role = "operator"
        assert run_cli("check", "--controller-url", controller.url, "--api-key", GOOD_KEY) == 22
    assert "accepts this key" in capsys.readouterr().out
    assert not (tmp_path / "settings.json").exists()


def test_the_agent_waits_for_a_controller_that_is_off(run_cli, caplog):
    """It used to give up after 6 tries."""
    with FakeController() as controller:
        controller.after = (0, *REMOVED)
        failures = iter([(503, b"starting")] * 10)
        controller.answers["/healthz"] = (503, b"starting")
        original = main.ControllerClient.identify

        async def identify(self):
            if next(failures, None) is None:
                controller.answers.pop("/healthz", None)
            return await original(self)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(main.ControllerClient, "identify", identify)
            assert run_cli("run", "--controller-url", controller.url, "--api-key", GOOD_KEY) == 40
        assert len(controller.registrations) == 1
    assert caplog.text.count("Next step") == 1  # said once in full, not ten times


def test_a_new_address_is_registered_again(run_cli, monkeypatch):
    addresses = iter(["http://192.0.2.1:8010", "http://192.0.2.1:8010"])
    monkeypatch.setattr(
        main, "_advertised", lambda s, port: (next(addresses, "http://192.0.2.2:8010"), None)
    )
    with FakeController() as controller:
        controller.after = (4, *REMOVED)
        run_cli("run", "--controller-url", controller.url, "--api-key", GOOD_KEY)
        sent = [r["agent_url"] for r in controller.registrations]
    assert sent == ["http://192.0.2.1:8010", "http://192.0.2.2:8010"]


def test_an_address_only_this_computer_can_use_is_a_warning():
    listening = AgentSettings(controller_url="http://192.0.2.9:8000", exec_host="127.0.0.1")
    url, warning = main._advertised(listening, 8010)
    assert url == "http://127.0.0.1:8010" and "can't send tasks here" in warning
    local = AgentSettings(controller_url="http://127.0.0.1:8000", exec_host="127.0.0.1")
    assert main._advertised(local, 8010) == ("http://127.0.0.1:8010", None)


@pytest.mark.parametrize("url", ["192.0.2.1:8010", "http://0.0.0.0:8010", "http://a:8010/x"])
def test_an_advertised_address_the_controller_would_refuse(run_cli, capsys, url):
    flags = ("--api-key", GOOD_KEY, "--advertise-url", url)
    with FakeController() as controller:
        assert run_cli("run", "--controller-url", controller.url, *flags) == 51
    assert "advertised address" in capsys.readouterr().err


def test_mdns_announces_the_advertised_address():
    found = main._discovery_target("http://127.0.0.7:9000", "http://192.0.2.9:8000", 8010)
    assert found == ("127.0.0.7", 9000)


def test_the_profile_says_what_is_enabled_and_which_version():
    off = main._with_capabilities({}, AgentSettings())["extra"]
    assert off["agent_version"] == lycosa_agent.__version__
    assert not off["agent_capabilities"]["filesystem_access"]
    on = AgentSettings(workspace_roots=["/x"], agent_commands=True)
    enabled = main._with_capabilities({}, on)["extra"]["agent_capabilities"]
    assert enabled["filesystem_access"] and enabled["shell_execution"]


def test_agent_backend_and_desktop_have_one_version():
    """A computer's agent is compared with its controller, so they move together."""
    desktop = ROOT / "desktop-tauri"
    if not desktop.is_dir():
        pytest.skip("not in the repository")
    toml = {
        name: tomllib.loads((ROOT / name).read_text(encoding="utf-8"))
        for name in ("backend/pyproject.toml", "desktop-tauri/src-tauri/Cargo.toml")
    }
    versions = {
        "agent": lycosa_agent.__version__,
        "backend": toml["backend/pyproject.toml"]["project"]["version"],
        "desktop": json.loads((desktop / "package.json").read_text(encoding="utf-8"))["version"],
        "desktop (rust)": toml["desktop-tauri/src-tauri/Cargo.toml"]["package"]["version"],
        # each installs the agent of its own version
        **{
            f"install-agent{end}": re.search(
                r"""^ *\$?VERSION *= *"([\d.]+)"$""",
                (ROOT / f"scripts/install-agent{end}").read_text(encoding="utf-8"),
                re.MULTILINE | re.IGNORECASE,
            )[1]
            for end in (".ps1", ".sh")
        },
        "agent/README.md": re.search(
            r"/tags/v([\d.]+)\.zip", (ROOT / "agent/README.md").read_text(encoding="utf-8")
        )[1],
    }
    assert len(set(versions.values())) == 1, versions
    assert re.fullmatch(r"\d+\.\d+\.\d+", lycosa_agent.__version__)
