"""The Windows installer's hooks (src-tauri/windows/hooks.nsh), run for real.

A small installer with the same hooks, copying a "runtime" the way Tauri's NSIS
template does, is built with makensis and installed over an older version. It
runs natively on Windows and with Wine elsewhere; without makensis (and Wine)
the tests skip themselves.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

TAURI = Path(__file__).resolve().parent.parent / "src-tauri"

# Tauri's template (tauri-bundler 2.10, installer.nsi): the hooks file comes
# before the defines, and the hook runs before the app is closed and the new
# files are copied over the old ones.
TEMPLATE = r"""
Unicode true
!include MUI2.nsh
!include LogicLib.nsh
{include}
!define PRODUCTNAME "Lycosa"
!define MAINBINARYNAME "lycosa-desktop"
Name "Lycosa"
OutFile "{out}"
InstallDir "{target}"
RequestExecutionLevel user
!macro CheckIfAppIsRunning executablePath productName
  !define UniqueID ${{__LINE__}}
  IfFileExists "$INSTDIR\cancel" 0 go_${{UniqueID}}
    Abort
  go_${{UniqueID}}:
  !undef UniqueID
!macroend
Section Install
  SetOutPath $INSTDIR
  !ifmacrodef NSIS_HOOK_PREINSTALL
    !insertmacro NSIS_HOOK_PREINSTALL
  !endif
  !insertmacro CheckIfAppIsRunning "$INSTDIR\${{MAINBINARYNAME}}.exe" "${{PRODUCTNAME}}"
  File /r "{files}{sep}runtime"
SectionEnd
"""


def hooks() -> Path | None:
    nsis = json.loads((TAURI / "tauri.conf.json").read_text(encoding="utf-8"))
    name = nsis["bundle"]["windows"]["nsis"].get("installerHooks")
    return TAURI / name if name else None


def makensis() -> str:
    bundled = Path(os.environ.get("LOCALAPPDATA", "")) / "tauri" / "NSIS" / "makensis.exe"
    found = shutil.which("makensis") or (str(bundled) if bundled.is_file() else None)
    if not found or (os.name != "nt" and not shutil.which("wine")):
        pytest.skip("needs makensis, and Wine when not on Windows")
    return found


def windows_path(path: Path) -> str:
    return str(path) if os.name == "nt" else "Z:" + str(path).replace("/", "\\")


def runtime(root: Path, version: str, **extra: str) -> None:
    """What a version of Lycosa installs, as far as these tests care."""
    site = root / "runtime" / "python" / "Lib" / "site-packages"
    dist = site / f"lycosa_backend-{version}.dist-info"
    files = {
        root / "runtime" / "runtime.json": json.dumps({"backend": version}),
        dist / "METADATA": f"Metadata-Version: 2.1\nName: lycosa-backend\nVersion: {version}\n",
        root / "runtime" / "backend" / "app" / "main.py": f"# {version}\n",
        root / "runtime" / "agent" / "lycosa_agent" / "main.py": f"# {version}\n",
        root / "runtime" / "postgres" / "bin" / "postgres.exe": "same in every version\n",
        **{root / "runtime" / name: text for name, text in extra.items()},
    }
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")


def install(tmp_path: Path, target: Path) -> int:
    compiler = makensis()
    files = tmp_path / "new"
    runtime(files, "0.7.0")
    hook = hooks()
    script = tmp_path / "installer.nsi"
    setup = tmp_path / "setup.exe"
    script.write_text(
        TEMPLATE.format(
            include=f'!include "{hook}"' if hook else "",
            out=setup, target=windows_path(target), files=files, sep=os.sep,
        ),
        encoding="utf-8",
    )
    built = subprocess.run([compiler, "-V2", str(script)], capture_output=True, text=True)
    assert built.returncode == 0, built.stdout + built.stderr
    command = [str(setup), "/S"] if os.name == "nt" else ["wine", str(setup), "/S"]
    # Debian's Wine 9 crashes when TMPDIR is set
    env = {k: v for k, v in os.environ.items() if k != "TMPDIR"}
    return subprocess.run(command, capture_output=True, timeout=180, env=env).returncode


def installed_versions(target: Path) -> list[str]:
    site = target / "runtime" / "python" / "Lib" / "site-packages"
    return sorted(
        d.version for d in importlib.metadata.distributions(name="lycosa-backend", path=[str(site)])
    )


def test_an_upgrade_leaves_nothing_of_the_older_version(tmp_path: Path) -> None:
    # 0.7.0 installed over 0.4.0 and 0.5.0 called itself 0.4.0
    target = tmp_path / "Lycosa"
    old = "backend/alembic/versions/0001_renamed_since.py"
    runtime(target, "0.4.0", **{old: "# an old migration\n"})
    runtime(target, "0.5.0")
    assert installed_versions(target) == ["0.4.0", "0.5.0"]

    assert install(tmp_path, target) == 0

    assert installed_versions(target) == ["0.7.0"]
    assert not (target / "runtime" / old).exists()
    assert (target / "runtime" / "agent" / "lycosa_agent" / "main.py").read_text() == "# 0.7.0\n"
    assert (target / "runtime" / "postgres" / "bin" / "postgres.exe").is_file()


def test_a_first_install_works(tmp_path: Path) -> None:
    target = tmp_path / "Lycosa"
    assert install(tmp_path, target) == 0
    assert installed_versions(target) == ["0.7.0"]


def test_a_folder_that_is_not_lycosas_is_left_alone(tmp_path: Path) -> None:
    # someone's own "runtime" folder where they chose to install
    target = tmp_path / "Tools"
    mine = target / "runtime" / "python" / "mine.py"
    mine.parent.mkdir(parents=True)
    mine.write_text("keep")
    assert install(tmp_path, target) == 0
    assert mine.read_text() == "keep"


def test_cancelling_keeps_the_installed_version_whole(tmp_path: Path) -> None:
    # "Lycosa is running, close it?" answered with Cancel
    target = tmp_path / "Lycosa"
    runtime(target, "0.5.0")
    (target / "cancel").write_text("")
    install(tmp_path, target)
    assert installed_versions(target) == ["0.5.0"]
    assert (target / "runtime" / "backend" / "app" / "main.py").read_text() == "# 0.5.0\n"
