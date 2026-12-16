"""CPU: model, architecture, cores, sockets/NUMA and the SIMD level that matters
for CPU inference (AVX-512 / AVX2 on x86, NEON / SVE on ARM, V on RISC-V)."""

from __future__ import annotations

import re
from typing import Any

from lycosa_agent.probes.base import ProbeResult, to_int
from lycosa_agent.probes.env import HostEnv

# x86 flags worth reporting (a subset of /proc/cpuinfo's long list)
_X86_FLAGS = ("avx", "avx2", "fma", "f16c", "avx512f", "avx512_bf16", "avx512_vnni", "amx_tile")
_ARM_FLAGS = ("asimd", "asimddp", "i8mm", "sve", "sve2", "bf16")
_WIN_CPU_KEY = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"


def _arch(machine: str) -> str:
    m = machine.lower()
    if m in ("x86_64", "amd64", "x64"):
        return "x86_64"
    if m in ("arm64", "aarch64", "armv8l"):
        return "arm64"
    if m.startswith("armv7") or m == "arm":
        return "arm32"
    if m.startswith("riscv"):
        return "riscv64"
    if m in ("i386", "i686", "x86"):
        return "x86"
    return m or "unknown"


def simd_level(arch: str, flags: set[str]) -> str:
    """The best SIMD class for llama.cpp-style CPU inference."""
    if arch in ("x86_64", "x86"):
        if "avx512f" in flags:
            return "avx512"
        if "avx2" in flags:
            return "avx2"
        if "avx" in flags:
            return "avx"
        return "none"
    if arch in ("arm64", "arm32"):
        if "sve" in flags or "sve2" in flags:
            return "sve"
        if "asimd" in flags or "neon" in flags or arch == "arm64":
            return "neon"
        return "none"
    if arch == "riscv64":
        return "rvv" if "rvv" in flags else "none"
    return "none"


def _linux(env: HostEnv, arch: str) -> tuple[dict[str, Any], list[str]]:
    info = env.read("/proc/cpuinfo") or ""
    notes: list[str] = []
    model = None
    flags: set[str] = set()
    sockets: set[str] = set()
    for line in info.splitlines():
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key in ("model name", "cpu model", "uarch") and not model:
            model = value
        elif key in ("flags", "features") and not flags:
            flags = set(value.split())
        elif key == "isa" and not flags:  # RISC-V: rv64imafdcv_...
            base = value.split("_", 1)[0]
            if re.fullmatch(r"rv\d+[a-z]*", base) and "v" in base[4:]:
                flags.add("rvv")
        elif key == "physical id":
            sockets.add(value)
        elif key == "model" and value and not value.isdigit() and not model:
            model = value  # Raspberry Pi: "Raspberry Pi 5 Model B Rev 1.0"
    if not model:
        board = (env.read("/proc/device-tree/model") or "").strip("\x00\n ")
        model = board or None
    numa = [n for n in env.listdir("/sys/devices/system/node") if re.fullmatch(r"node\d+", n)]
    data = {
        "model": model,
        "flags": sorted(f for f in flags if f in (*_X86_FLAGS, *_ARM_FLAGS, "rvv", "neon")),
        "sockets": len(sockets) or 1,
        "numa_nodes": len(numa) or 1,
    }
    data["_all_flags"] = flags
    if not info:
        notes.append("/proc/cpuinfo unreadable")
    return data, notes


def _darwin(env: HostEnv, arch: str) -> tuple[dict[str, Any], list[str]]:
    model = (env.run(["sysctl", "-n", "machdep.cpu.brand_string"]) or "").strip() or None
    flags: set[str] = set()
    if arch == "arm64":
        flags.add("asimd")
        for name, flag in (
            ("hw.optional.arm.FEAT_I8MM", "i8mm"),
            ("hw.optional.arm.FEAT_BF16", "bf16"),
        ):
            if (env.run(["sysctl", "-n", name]) or "").strip() == "1":
                flags.add(flag)
    else:
        leaf7 = (env.run(["sysctl", "-n", "machdep.cpu.leaf7_features"]) or "").lower()
        features = (env.run(["sysctl", "-n", "machdep.cpu.features"]) or "").lower()
        words = set(leaf7.split()) | set(features.split())
        for name in ("avx1.0", "avx2", "fma", "f16c", "avx512f"):
            if name in words:
                flags.add("avx" if name == "avx1.0" else name)
    data = {"model": model, "flags": sorted(flags), "sockets": 1, "numa_nodes": 1}
    data["_all_flags"] = flags
    return data, []


def _windows(env: HostEnv, arch: str) -> tuple[dict[str, Any], list[str]]:
    values = env.registry_values(_WIN_CPU_KEY)
    model = str(values.get("ProcessorNameString", "")).strip() or None
    flags: set[str] = set()
    notes: list[str] = []
    features = env.win_cpu_features()
    if features is None:
        notes.append("CPU feature query unavailable")
    else:
        flags |= {name for name, on in features.items() if on}
    if arch == "arm64":
        flags.add("asimd")
    data = {"model": model, "flags": sorted(flags), "sockets": 1, "numa_nodes": 1}
    data["_all_flags"] = flags
    return data, notes


def probe_cpu(env: HostEnv) -> ProbeResult:
    arch = _arch(env.machine)
    try:
        if env.system == "Linux":
            data, notes = _linux(env, arch)
            source = "/proc/cpuinfo"
        elif env.system == "Darwin":
            data, notes = _darwin(env, arch)
            source = "sysctl"
        elif env.system == "Windows":
            data, notes = _windows(env, arch)
            source = "registry + IsProcessorFeaturePresent"
        else:
            data, notes, source = {"flags": [], "_all_flags": set()}, ["unsupported OS"], "none"
    except Exception as exc:  # a probe never takes the agent down
        return ProbeResult(
            value={"arch": arch}, confidence="low", source="error", error=str(exc)[:200]
        )
    counts = env.cpu_counts()
    all_flags = data.pop("_all_flags", set())
    value = {
        "model": data.get("model") or env.machine or "unknown",
        "arch": arch,
        "logical_cores": counts.get("logical") or 1,
        "physical_cores": counts.get("physical"),
        "sockets": data.get("sockets", 1),
        "numa_nodes": data.get("numa_nodes", 1),
        "flags": data.get("flags", []),
        "simd": simd_level(arch, set(all_flags)),
    }
    confidence = "high" if data.get("model") and counts.get("physical") else "medium"
    return ProbeResult(value=value, confidence=confidence, source=source, notes=notes)


__all__ = ["probe_cpu", "simd_level", "to_int"]
