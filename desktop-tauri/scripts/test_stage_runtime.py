"""Tests for the runtime staging script's file pruning and checks."""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import os
import py_compile
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).with_name("stage_runtime.py")
_spec = importlib.util.spec_from_file_location("stage_runtime", _SCRIPT)
stage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(stage)


def test_backend_metadata_refresh_replaces_the_previous_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(stage, "stdlib_dir", lambda _: tmp_path)
    monkeypatch.setattr(stage, "backend_version", lambda: "0.5.0")
    stage.write_backend_metadata(tmp_path)
    site = tmp_path / "site-packages"
    unrelated = site / "another_package-1.0.dist-info"
    unrelated.mkdir()
    (unrelated / "METADATA").write_text("Name: another-package\nVersion: 1.0\n")

    monkeypatch.setattr(stage, "backend_version", lambda: "0.7.0")
    stage.write_backend_metadata(tmp_path)
    stage.write_backend_metadata(tmp_path)

    versions = [
        dist.version for dist in importlib.metadata.distributions(path=[str(site)])
        if dist.metadata["Name"] == "lycosa-backend"
    ]
    assert versions == ["0.7.0"]
    assert (unrelated / "METADATA").is_file()


def test_refresh_updates_the_version_this_computer_shows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # a refreshed 0.7.0 runtime still said "Lycosa API 0.4.0"
    out = tmp_path / "runtime"
    python = out / "python"
    python.mkdir(parents=True)
    (python / "python").write_text("")
    (out / "runtime.json").write_text('{"target": "t", "postgres": "16.15.0", "backend": "0.4.0"}')
    for step in ("stage_sources", "write_backend_metadata", "compile_application_bytecode", "smoke_check"):
        monkeypatch.setattr(stage, step, lambda *_: None)
    monkeypatch.setattr(stage, "python_exe", lambda _: python / "python")
    monkeypatch.setattr(stage, "backend_version", lambda: "0.7.0")
    monkeypatch.setattr(sys, "argv", ["stage_runtime.py", "--refresh-sources", "--out", str(out)])
    stage.main()
    assert json.loads((out / "runtime.json").read_text()) == {
        "target": "t", "postgres": "16.15.0", "backend": "0.7.0",
    }


def test_application_refresh_replaces_unchecked_bytecode_and_detects_later_edits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = tmp_path / "backend"
    backend.mkdir()
    (tmp_path / "agent").mkdir()
    source = backend / "cli_runtime_probe.py"
    source.write_text("value = 'old'\n")
    old_time = source.stat().st_mtime_ns
    cache = py_compile.compile(
        str(source), invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH
    )
    source.write_text("value = 'new'\n")
    os.utime(source, ns=(old_time, old_time))

    def imported_value() -> str:
        return subprocess.check_output(
            [sys.executable, "-B", "-c", "import cli_runtime_probe; print(cli_runtime_probe.value)"],
            cwd=backend, env=stage.clean_env(), text=True,
        ).strip()

    assert imported_value() == "old"  # Reproduces the bundled-runtime regression.
    monkeypatch.setattr(stage, "python_exe", lambda _: Path(sys.executable))
    stage.compile_application_bytecode(tmp_path / "python", tmp_path)
    assert int.from_bytes(Path(cache).read_bytes()[4:8], "little") == 3
    assert imported_value() == "new"
    source.write_text("value = 'fix'\n")
    os.utime(source, ns=(old_time, old_time))
    assert imported_value() == "fix"  # Hash validation works with -B/read-only caches.


def _symlink(link: Path, target: str) -> None:
    try:
        os.symlink(target, link)
    except OSError:
        pytest.skip("symlinks need developer mode or admin on Windows")


def _postgres_tree(root: Path) -> Path:
    postgres = root / "postgres"
    for sub in ("bin", "lib", "share/extension"):
        (postgres / sub).mkdir(parents=True)
    (postgres / "bin" / "postgres").write_text("kept")
    (postgres / "lib" / "libpq.5.dylib").write_text("kept")
    return postgres


def test_prune_removes_library_symlinks_with_their_targets(tmp_path: Path) -> None:
    # Unix PostgreSQL builds ship libpgtypes.dylib -> libpgtypes.3.dylib; a
    # link left dangling after its target is pruned breaks the Tauri build.
    postgres = _postgres_tree(tmp_path)
    lib = postgres / "lib"
    (lib / "libpgtypes.3.dylib").write_text("pruned")
    _symlink(lib / "libpgtypes.dylib", "libpgtypes.3.dylib")
    (lib / "libecpg.so.6.16").write_text("pruned")
    _symlink(lib / "libecpg.so.6", "libecpg.so.6.16")
    _symlink(lib / "libecpg.so", "libecpg.so.6")

    stage.prune_postgres(postgres)

    left = sorted(p.name for p in lib.iterdir())
    assert left == ["libpq.5.dylib"]


def test_prune_removes_extension_files_and_keeps_the_rest(tmp_path: Path) -> None:
    postgres = _postgres_tree(tmp_path)
    ext = postgres / "share" / "extension"
    (ext / "uuid-ossp.control").write_text("pruned")
    (ext / "uuid-ossp--1.1.sql").write_text("pruned")
    (ext / "plpgsql.control").write_text("kept")
    (postgres / "lib" / "uuid-ossp.so").write_text("pruned")
    (postgres / "bin" / "ecpg").write_text("pruned")

    stage.prune_postgres(postgres)

    assert sorted(p.name for p in ext.iterdir()) == ["plpgsql.control"]
    assert sorted(p.name for p in (postgres / "lib").iterdir()) == ["libpq.5.dylib"]
    assert sorted(p.name for p in (postgres / "bin").iterdir()) == ["postgres"]


def test_dangling_symlinks_fail_staging_with_their_paths(tmp_path: Path) -> None:
    (tmp_path / "lib").mkdir()
    (tmp_path / "lib" / "real.so").write_text("x")
    _symlink(tmp_path / "lib" / "ok.so", "real.so")
    stage.check_no_dangling_symlinks(tmp_path)

    _symlink(tmp_path / "lib" / "gone.so", "missing.so")
    with pytest.raises(SystemExit, match="dangling"):
        stage.check_no_dangling_symlinks(tmp_path)


def test_unresolved_libraries_are_all_reported(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_ldd(cmd: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        out = "\tlibc.so.6 => /lib/x86_64-linux-gnu/libc.so.6 (0x0)\n"
        if Path(cmd[1]).name == "bad.so":
            out += "\tlibossp-uuid.so.16 => not found\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(stage.subprocess, "run", fake_ldd)
    (tmp_path / "good.so").write_bytes(b"\x7fELF" + bytes(12))
    (tmp_path / "notes.txt").write_text("not an ELF file")
    stage.check_linked_libraries(tmp_path)

    (tmp_path / "bad.so").write_bytes(b"\x7fELF" + bytes(12))
    with pytest.raises(SystemExit, match="1 shared libraries"):
        stage.check_linked_libraries(tmp_path)


def test_the_agent_comes_with_its_browser_part(tmp_path: Path) -> None:
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\ndependencies = ["a>=1"]\n'
        '[project.optional-dependencies]\ndev = ["b"]\nbrowser = ["playwright>=1.60"]\n',
        encoding="utf-8",
    )
    assert stage.project_dependencies(pyproject) == ["a>=1"]
    assert stage.project_dependencies(pyproject, "browser") == ["a>=1", "playwright>=1.60"]
    # the version that the tests passed with, and nothing newer by itself
    assert "\nplaywright==" in stage.CONSTRAINTS.read_text(encoding="utf-8")


def test_githubs_checks_use_the_versions_that_are_shipped() -> None:
    """Else they pass with packages that no installer has."""
    root = stage.DESKTOP.parent
    checks = (root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    shipped = f"-c ../{stage.CONSTRAINTS.relative_to(root).as_posix()}"
    installs = [line for line in checks.splitlines() if "pip install -e" in line]
    newest = [line for line in installs if "matrix.extras" in line]  # may fail
    assert len(installs) == 3 and len(newest) == 1
    assert all(line.endswith(shipped) for line in installs if line not in newest)
