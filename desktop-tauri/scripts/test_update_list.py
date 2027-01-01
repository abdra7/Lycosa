"""The update list of a release, signed with the same tool as the release, with a key that is
made here and thrown away."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import update_list

DESKTOP = Path(__file__).resolve().parent.parent
TAURI = DESKTOP / "node_modules" / "@tauri-apps" / "cli" / "tauri.js"
NODE = shutil.which("node")
CHANGES = """# Changelog

## [0.12.0] - 2027-02-01

**Faster.** The update
adds no table.

### Added

- More

## [0.11.0] - 2027-01-02

Other.
"""

pytestmark = pytest.mark.skipif(not (NODE and TAURI.is_file()), reason="needs npm ci")


def tauri(*args: object) -> None:
    command = [NODE, str(TAURI), "signer", *map(str, args)]
    subprocess.run(command, check=True, capture_output=True)


@pytest.fixture(scope="module")
def keys(tmp_path_factory):
    folder = tmp_path_factory.mktemp("keys")
    for name in ("ours", "other"):
        tauri("generate", "--ci", "-p", "a password", "-w", folder / name)
    return folder


@pytest.fixture
def release(keys, tmp_path):
    for pattern in update_list.FILES.values():
        file = tmp_path / pattern.format("0.12.0")
        file.write_bytes(file.name.encode())
        sign(keys / "ours", file)
    return tmp_path


def sign(key: Path, file: Path, version: str = "0.12.0") -> None:
    tauri("sign", "-f", key, "-p", "a password", "--app-version", version, file)


def make(folder: Path, keys: Path) -> dict:
    key = (keys / "ours.pub").read_text()
    return update_list.make("0.12.0", folder, key, CHANGES)


def test_the_list_names_the_files_of_the_release_with_their_signatures(release, keys, monkeypatch):
    made = make(release, keys)
    assert made["version"] == "0.12.0" and made["notes"] == "**Faster.** The update adds no table."
    windows = made["platforms"]["windows-x86_64"]
    place = "https://github.com/abdra7/Lycosa/releases/download/v0.12.0/"
    assert windows["url"] == place + "Lycosa-windows-x64-setup-0.12.0.exe"
    assert windows["signature"] == (release / "Lycosa-windows-x64-setup-0.12.0.exe.sig").read_text()

    monkeypatch.setattr(update_list, "public_key", lambda: (keys / "ours.pub").read_text())
    update_list.main("0.12.0", release)
    assert set(json.loads((release / "latest.json").read_text())["platforms"]) == set(
        update_list.FILES
    )
    assert not list(release.glob("*.sig"))


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda file, keys: sign(keys / "other", file), "another key"),
        (lambda file, keys: file.write_bytes(b"changed after it"), "doesn't belong"),
        (lambda file, keys: sign(keys / "ours", file, "0.11.0"), "another version"),
        (lambda file, keys: file.with_name(f"{file.name}.sig").unlink(), "missing"),
    ],
)
def test_a_release_that_no_app_could_install_is_stopped(release, keys, change, said):
    change(release / "Lycosa-linux-x86_64-0.12.0.AppImage", keys)
    with pytest.raises(SystemExit, match=said):
        make(release, keys)


def test_the_key_is_looked_at_before_anything_is_built(keys, tmp_path, monkeypatch):
    monkeypatch.setattr(update_list, "public_key", lambda: (keys / "ours.pub").read_text())
    small = tmp_path / "small"
    small.write_text("Lycosa")
    sign(keys / "ours", small)
    update_list.check_file("0.12.0", small)
    sign(keys / "other", small)
    with pytest.raises(SystemExit, match="another key"):
        update_list.check_file("0.12.0", small)


def test_without_a_public_key_there_is_no_release(release):
    with pytest.raises(SystemExit, match="no public key"):
        update_list.make("0.12.0", release, "", CHANGES)


def test_the_files_are_those_that_the_workflow_collects():
    """A name that changes in one place only would leave every app without updates."""
    steps = (DESKTOP.parent / ".github/workflows/desktop-bundles.yml").read_text("utf-8")
    for pattern in update_list.FILES.values():
        assert re.search(re.escape(f'"dist-release/{pattern.format("$VERSION")}"'), steps), pattern
