"""What the probes may ask of the machine, behind one small interface.

The real host reads files, runs short commands and queries the registry. Tests
replace it with a recorded fixture (command outputs, sysfs/proc files,
registry keys), so every probe runs the same code on any OS in CI.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import httpx
import psutil

from lycosa_agent.netcheck import direct_mounts

_COMMAND_TIMEOUT = 10


class HostEnv:
    """The live machine."""

    def __init__(self) -> None:
        self.system = platform.system()  # Linux | Windows | Darwin
        self.machine = platform.machine()
        self.release = platform.release()
        self.environ: Mapping[str, str] = os.environ
        self.home = str(Path.home())

    # files -----------------------------------------------------------------
    def read(self, path: str) -> str | None:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read(1_000_000)
        except OSError:
            return None

    def listdir(self, path: str) -> list[str]:
        try:
            return sorted(os.listdir(path))
        except OSError:
            return []

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def realpath(self, path: str) -> str:
        return os.path.realpath(path)

    # commands --------------------------------------------------------------
    def which(self, name: str) -> bool:
        return shutil.which(name) is not None

    def run(self, argv: list[str], timeout: int = _COMMAND_TIMEOUT) -> str | None:
        """stdout of a short, fixed command, or None when it is missing or fails."""
        if shutil.which(argv[0]) is None:
            return None
        try:
            done = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                stdin=subprocess.DEVNULL,
            )
        except (subprocess.SubprocessError, OSError):
            return None
        return done.stdout if done.returncode == 0 else None

    # Windows registry ------------------------------------------------------
    def registry_subkeys(self, key: str) -> list[str]:
        if self.system != "Windows":
            return []
        import winreg  # type: ignore[import-not-found,unused-ignore]

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
                names = []
                index = 0
                while True:
                    try:
                        names.append(winreg.EnumKey(handle, index))
                    except OSError:
                        break
                    index += 1
                return names
        except OSError:
            return []

    def registry_values(self, key: str) -> dict[str, Any]:
        if self.system != "Windows":
            return {}
        import winreg  # type: ignore[import-not-found,unused-ignore]

        values: dict[str, Any] = {}
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as handle:
                index = 0
                while True:
                    try:
                        name, value, _kind = winreg.EnumValue(handle, index)
                    except OSError:
                        break
                    values[name] = value
                    index += 1
        except OSError:
            pass
        return values

    def win_cpu_features(self) -> dict[str, bool] | None:
        if self.system != "Windows":
            return None
        import ctypes

        present = ctypes.windll.kernel32.IsProcessorFeaturePresent  # type: ignore[attr-defined,unused-ignore]
        return {
            "avx": bool(present(39)),
            "avx2": bool(present(40)),
            "avx512f": bool(present(41)),
        }

    # psutil / disk / http --------------------------------------------------
    def memory(self) -> dict[str, int]:
        vm = psutil.virtual_memory()
        swap = psutil.swap_memory()
        return {"total": vm.total, "available": vm.available, "swap_total": swap.total}

    def cpu_counts(self) -> dict[str, int | None]:
        return {
            "logical": psutil.cpu_count(logical=True),
            "physical": psutil.cpu_count(logical=False),
        }

    def disk_usage(self, path: str) -> dict[str, int] | None:
        try:
            usage = shutil.disk_usage(path)
        except OSError:
            return None
        return {"total": usage.total, "free": usage.free}

    def http_json(self, url: str, timeout: float = 3) -> Any:
        """GET a JSON document from a local runtime; None when unreachable."""
        try:
            with httpx.Client(timeout=timeout, mounts=direct_mounts(url)) as client:
                response = client.get(url)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError):
            return None


class FixtureEnv(HostEnv):
    """A recorded machine: everything comes from one JSON document."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.system = data.get("system", "Linux")
        self.machine = data.get("machine", "x86_64")
        self.release = data.get("release", "")
        self.environ = data.get("environ", {})
        self.home = data.get("home", "/home/user")
        self._files: dict[str, str] = data.get("files", {})
        self._dirs: dict[str, list[str]] = data.get("dirs", {})
        self._links: dict[str, str] = data.get("links", {})
        self._commands: dict[str, str] = data.get("commands", {})
        self._which: set[str] = set(data.get("which", [])) | {
            c.split(" ", 1)[0] for c in self._commands
        }
        self._registry: dict[str, dict[str, Any]] = data.get("registry", {})
        self._win_features = data.get("win_cpu_features")
        self._memory = data.get("memory", {"total": 0, "available": 0, "swap_total": 0})
        self._cpu_counts = data.get("cpu_counts", {"logical": 1, "physical": 1})
        self._disks: dict[str, dict[str, int]] = data.get("disks", {})
        self._http: dict[str, Any] = data.get("http", {})

    @classmethod
    def load(cls, path: str | Path) -> FixtureEnv:
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    def read(self, path: str) -> str | None:
        return self._files.get(path)

    def listdir(self, path: str) -> list[str]:
        if path in self._dirs:
            return sorted(self._dirs[path])
        prefix = path.rstrip("/") + "/"
        children = {p[len(prefix) :].split("/", 1)[0] for p in self._files if p.startswith(prefix)}
        return sorted(children)

    def exists(self, path: str) -> bool:
        prefix = path.rstrip("/") + "/"
        return (
            path in self._files
            or path in self._dirs
            or path in self._disks
            or any(p.startswith(prefix) for p in self._files)
        )

    def realpath(self, path: str) -> str:
        return self._links.get(path, path)

    def which(self, name: str) -> bool:
        return name in self._which

    def run(self, argv: list[str], timeout: int = _COMMAND_TIMEOUT) -> str | None:
        return self._commands.get(" ".join(argv))

    def registry_subkeys(self, key: str) -> list[str]:
        prefix = key + "\\"
        return sorted(
            {k[len(prefix) :].split("\\", 1)[0] for k in self._registry if k.startswith(prefix)}
        )

    def registry_values(self, key: str) -> dict[str, Any]:
        values = dict(self._registry.get(key, {}))
        for name, value in values.items():  # REG_BINARY is recorded as "bytes:<hex>"
            if isinstance(value, str) and value.startswith("bytes:"):
                values[name] = bytes.fromhex(value[6:])
        return values

    def win_cpu_features(self) -> dict[str, bool] | None:
        return self._win_features

    def memory(self) -> dict[str, int]:
        return dict(self._memory)

    def cpu_counts(self) -> dict[str, int | None]:
        return dict(self._cpu_counts)

    def disk_usage(self, path: str) -> dict[str, int] | None:
        return self._disks.get(path)

    def http_json(self, url: str, timeout: float = 3) -> Any:
        return self._http.get(url)
