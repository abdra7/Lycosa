"""NPUs (Intel AI Boost, AMD XDNA / Ryzen AI, Qualcomm Hexagon, Apple Neural
Engine): listed so the user sees them, and marked as not used by the current
runtimes (Ollama and llama.cpp run on CPU/GPU only)."""

from __future__ import annotations

import re

from lycosa_agent.probes.base import ProbeResult
from lycosa_agent.probes.env import HostEnv

_NOTE = "not used by current runtimes (Ollama/llama.cpp use the CPU and GPU)"
_LINUX_DRIVERS = {
    "intel_vpu": ("intel", "Intel NPU"),
    "amdxdna": ("amd", "AMD XDNA NPU"),
    "qaic": ("qualcomm", "Qualcomm Cloud AI"),
    "habanalabs": ("intel", "Intel Gaudi"),
}
# Windows "Neural processors" device class (ComputeAccelerator)
_NPU_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{f01a9d53-3ff6-48d2-9f97-c8a7004be10c}"


def _npu(key: str, vendor: str, name: str, source: str) -> dict:
    return {
        "key": key,
        "vendor": vendor,
        "name": name,
        "used_by_runtimes": False,
        "note": _NOTE,
        "source": source,
    }


def probe_npus(env: HostEnv) -> ProbeResult:
    npus: list[dict] = []
    try:
        if env.system == "Linux":
            for accel in env.listdir("/sys/class/accel"):
                if not re.fullmatch(r"accel\d+", accel):
                    continue
                ue = env.read(f"/sys/class/accel/{accel}/device/uevent") or ""
                driver = next(
                    (ln.split("=", 1)[1] for ln in ue.splitlines() if ln.startswith("DRIVER=")), ""
                )
                vendor, name = _LINUX_DRIVERS.get(
                    driver, ("other", f"Accelerator ({driver or accel})")
                )
                npus.append(_npu(f"accel:{accel}", vendor, name, "/sys/class/accel"))
        elif env.system == "Windows":
            for sub in env.registry_subkeys(_NPU_CLASS):
                if not re.fullmatch(r"\d{4}", sub):
                    continue
                name = str(env.registry_values(f"{_NPU_CLASS}\\{sub}").get("DriverDesc") or "")
                if not name:
                    continue
                lower = name.lower()
                vendor = (
                    "intel"
                    if "intel" in lower
                    else "amd"
                    if "amd" in lower
                    else "qualcomm"
                    if "qualcomm" in lower or "hexagon" in lower
                    else "other"
                )
                npus.append(_npu(f"winnpu:{sub}", vendor, name, "registry (neural processors)"))
        elif env.system == "Darwin" and env.machine == "arm64":
            npus.append(_npu("ane:0", "apple", "Apple Neural Engine", "Apple Silicon"))
    except Exception as exc:
        return ProbeResult(value=[], confidence="low", source="error", error=str(exc)[:200])
    return ProbeResult(value=npus, confidence="medium", source=env.system.lower() or "none")
