"""Memory: total and available RAM, the container/WSL limit when it is lower than
the host's, and swap (reported, never counted as model memory)."""

from __future__ import annotations

from lycosa_agent.probes.base import GB, ProbeResult, gb, to_int
from lycosa_agent.probes.env import HostEnv

_NO_LIMIT = 1 << 60  # cgroup v1 reports "no limit" as a huge number

_VM_VENDORS = ("qemu", "kvm", "vmware", "innotek", "virtualbox", "xen", "parallels", "bochs")


def virtualization(env: HostEnv) -> str:
    """none | wsl | container | vm (best effort; Linux only)."""
    if env.system != "Linux":
        return "none"
    version = (env.read("/proc/version") or "").lower()
    if "microsoft" in version or "WSL_DISTRO_NAME" in env.environ:
        return "wsl"
    cgroup = (env.read("/proc/1/cgroup") or "").lower()
    if (
        env.exists("/.dockerenv")
        or env.exists("/run/.containerenv")
        or any(word in cgroup for word in ("docker", "kubepods", "containerd", "lxc", "podman"))
    ):
        return "container"
    vendor = (env.read("/sys/class/dmi/id/sys_vendor") or "").lower()
    product = (env.read("/sys/class/dmi/id/product_name") or "").lower()
    if any(v in vendor or v in product for v in _VM_VENDORS) or (
        "microsoft" in vendor and "virtual" in product
    ):
        return "vm"
    return "none"


def _cgroup_limit(env: HostEnv) -> tuple[int | None, int | None]:
    """(limit, usage) in bytes from cgroup v2, else v1; (None, None) when unlimited."""
    raw = (env.read("/sys/fs/cgroup/memory.max") or "").strip()
    if raw and raw != "max":
        limit = to_int(raw)
        usage = to_int((env.read("/sys/fs/cgroup/memory.current") or "").strip())
        if limit:
            return limit, usage
    raw = (env.read("/sys/fs/cgroup/memory/memory.limit_in_bytes") or "").strip()
    limit = to_int(raw)
    if limit and limit < _NO_LIMIT:
        usage = to_int((env.read("/sys/fs/cgroup/memory/memory.usage_in_bytes") or "").strip())
        return limit, usage
    return None, None


def probe_memory(env: HostEnv) -> ProbeResult:
    try:
        mem = env.memory()
    except Exception as exc:
        return ProbeResult(value={}, confidence="low", source="error", error=str(exc)[:200])
    total = mem.get("total") or 0
    available = mem.get("available") or 0
    notes: list[str] = []
    limit_gb = None
    source = "psutil"
    if env.system == "Linux":
        limit, usage = _cgroup_limit(env)
        if limit and total and limit < total:
            total = limit
            free_in_limit = max(limit - (usage or 0), 0)
            available = min(available, free_in_limit)
            limit_gb = gb(limit)
            source = "psutil + cgroup"
            notes.append("memory limited by the container/cgroup")
    swaps = (env.read("/proc/swaps") or "") if env.system == "Linux" else ""
    value = {
        "total_gb": gb(total),
        "available_gb": gb(available) or 0.0,
        "limit_gb": limit_gb,
        "swap_gb": gb(mem.get("swap_total")) or 0.0,
        "swap_counted": False,
        "zram": "/dev/zram" in swaps,
        "pressure": bool(total) and available / total < 0.15,
    }
    if value["pressure"]:
        notes.append(f"only {available / GB:.1f} GB of RAM is free right now")
    confidence = "high" if total else "low"
    return ProbeResult(value=value, confidence=confidence, source=source, notes=notes)
