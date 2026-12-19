"""GPUs, vendor-neutral first, then enriched by vendor tools.

1. Enumerate every display device the OS knows about (Linux /sys/class/drm,
   Windows display-class registry keys, macOS system_profiler). An unknown or
   brand-new GPU still shows up, with "memory unknown".
2. Enrich with nvidia-smi (memory, compute capability, MIG instances) and the
   amdgpu/KFD sysfs nodes or rocm-smi (gfx target).
3. Decide per device which backend Ollama would use and whether it can use it
   (docs.ollama.com/gpu, checked 2026-12-16): CUDA needs compute capability
   ≥ 5.0; ROCm v7 covers a fixed gfx list; Vulkan is on by default on Windows
   and Linux for the rest; Metal on Apple Silicon; no GPU on Intel Macs.

Memory is never summed here: each device is reported alone. Unknown memory
stays None, never 0.
"""

from __future__ import annotations

import json
import re
from typing import Any

from lycosa_agent.probes.base import GB, ProbeResult, gb, to_float, to_int
from lycosa_agent.probes.env import HostEnv

PCI_VENDORS = {
    0x10DE: "nvidia",
    0x1002: "amd",
    0x1022: "amd",
    0x8086: "intel",
    0x106B: "apple",
    0x5143: "qualcomm",
    0x1AF4: "virtual",  # virtio
    0x15AD: "virtual",  # VMware SVGA
    0x1414: "virtual",  # Hyper-V / Microsoft Basic Display
    0x1234: "virtual",  # QEMU std VGA
    0x80EE: "virtual",  # VirtualBox
    0x1A03: "aspeed",  # server BMC display
    0x102B: "matrox",
}

# platform (non-PCI) DRM drivers: SoC GPUs
_PLATFORM_DRIVERS = {
    "vc4": "broadcom",
    "vc4-drm": "broadcom",
    "v3d": "broadcom",
    "panfrost": "arm",
    "panthor": "arm",
    "lima": "arm",
    "msm": "qualcomm",
    "asahi": "apple",
    "tegra": "nvidia",
    "nouveau": "nvidia",
}

# Ollama's ROCm v7 targets on Linux (docs.ollama.com/gpu)
ROCM_LINUX_TARGETS = frozenset(
    {
        "gfx908",
        "gfx90a",
        "gfx942",
        "gfx950",
        "gfx1030",
        "gfx1100",
        "gfx1101",
        "gfx1102",
        "gfx1150",
        "gfx1151",
        "gfx1200",
        "gfx1201",
    }
)
# Windows ROCm list is by card name (RX 7000 series and PRO W7000)
_ROCM_WINDOWS_NAMES = re.compile(
    r"RX 7900 (XTX|XT|GRE)|RX 7800 XT|RX 7700 XT|RX 7600( XT)?\b|PRO W7(900|800|700|600|500)",
    re.IGNORECASE,
)
# AMD integrated GPUs (APUs) by gfx target
_AMD_APU_TARGETS = frozenset(
    {"gfx90c", "gfx1013", "gfx1033", "gfx1035", "gfx1036", "gfx1037", "gfx1103", "gfx1150"}
    | {"gfx1151", "gfx1152", "gfx1153"}
)
_AMD_IGPU_NAME = re.compile(
    r"Radeon\(TM\) Graphics|Radeon Graphics|Radeon\(TM\) \d{3,4}[MS]\b|Radeon \d{3,4}[MS]\b"
    r"|Vega \d+ Graphics|Radeon\(TM\) Vega",
    re.IGNORECASE,
)
_INTEL_DGPU_NAME = re.compile(r"Arc(\(TM\))? (Pro )?[AB]\d{2,3}|Data Center GPU", re.IGNORECASE)
_VIRTUAL_NAME = re.compile(
    r"Basic Display|Basic Render|Remote Display|Hyper-V|VMware SVGA|VirtualBox|Parsec|"
    r"Virtual Display|IddSample|Citrix|Meta Virtual Monitor|spacedesk",
    re.IGNORECASE,
)
_MIG_LINE = re.compile(r"MIG\s+(\d+)g\.(\d+)gb\s+Device\s+(\d+):\s+\(UUID:\s*(MIG-[\w-]+)\)")
_GPU_LINE = re.compile(r"^GPU\s+(\d+):")

_DISPLAY_CLASS = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
_PCI_ID = re.compile(r"ven_([0-9a-f]{4})&dev_([0-9a-f]{4})", re.IGNORECASE)


def _pci_slot(text: str | None) -> str | None:
    """Normalise a PCI address to dddd:bb:dd.f (nvidia-smi pads the domain to 8)."""
    if not text:
        return None
    match = re.search(r"([0-9a-fA-F]{4,8}):([0-9a-fA-F]{2}):([0-9a-fA-F]{2})\.([0-7])", text)
    if not match:
        return None
    domain, bus, dev, fn = match.groups()
    return f"{int(domain, 16):04x}:{bus.lower()}:{dev.lower()}.{fn}"


def _uevent(text: str | None) -> dict[str, str]:
    result = {}
    for line in (text or "").splitlines():
        key, _, value = line.partition("=")
        if key:
            result[key.strip()] = value.strip()
    return result


def gfx_from_target_version(version: int) -> str | None:
    """KFD gfx_target_version (e.g. 110000, 90010) → LLVM target (gfx1100, gfx90a)."""
    if version <= 0:
        return None
    major, rest = divmod(version, 10000)
    minor, step = divmod(rest, 100)
    return f"gfx{major}{minor:x}{step:x}"


def _device(**fields: Any) -> dict[str, Any]:
    base = {
        "key": None,
        "vendor": "other",
        "name": None,
        "pci_id": None,
        "backend": "none",
        "memory_gb": None,
        "memory_free_gb": None,
        "memory_kind": "dedicated",
        "unified": False,
        "integrated": False,
        "virtual": False,
        "usable_by_ollama": None,
        "reason": None,
        "compute": None,
        "confidence": "low",
        "source": "",
    }
    base.update(fields)
    return base


def _decide_backend(dev: dict[str, Any], system: str) -> None:
    """Which backend Ollama would use for this device, and whether it can."""
    vendor = dev["vendor"]
    if dev["virtual"]:
        dev.update(backend="none", usable_by_ollama=False, reason="virtual display adapter")
        return
    if vendor == "nvidia":
        cc = to_float(dev.get("compute"))
        if dev.get("unified"):  # Jetson
            dev.update(backend="cuda", usable_by_ollama=True)
        elif cc is not None and cc < 5.0:
            dev.update(
                backend="none",
                usable_by_ollama=False,
                reason=f"compute capability {dev['compute']} is below Ollama's minimum 5.0",
            )
        elif system == "Darwin":
            dev.update(backend="none", usable_by_ollama=False, reason="no NVIDIA support on macOS")
        else:
            dev.update(backend="cuda", usable_by_ollama=True)
            if cc is None:
                dev["reason"] = "compute capability unknown (no nvidia-smi); assumed supported"
        return
    if vendor == "apple":
        dev.update(backend="metal", usable_by_ollama=True)
        return
    if system == "Darwin":  # AMD/Intel GPUs in Intel Macs
        dev.update(
            backend="none",
            usable_by_ollama=False,
            reason="Ollama uses the CPU on Intel Macs",
        )
        return
    if vendor == "amd":
        gfx = dev.get("compute")
        rocm = (system == "Linux" and gfx in ROCM_LINUX_TARGETS) or (
            system == "Windows" and dev.get("name") and _ROCM_WINDOWS_NAMES.search(dev["name"])
        )
        if rocm:
            dev.update(backend="rocm", usable_by_ollama=True)
        else:
            dev.update(
                backend="vulkan",
                usable_by_ollama=True,
                reason="not on Ollama's ROCm list; used through Vulkan",
            )
        return
    if vendor == "intel":
        dev.update(
            backend="vulkan",
            usable_by_ollama=True,
            reason="used through Vulkan"
            + (" (integrated GPUs can be unstable)" if dev["integrated"] else ""),
        )
        return
    if vendor == "qualcomm":
        dev.update(backend="vulkan", usable_by_ollama=None, reason="Vulkan support unverified")
        return
    dev.update(backend="none", usable_by_ollama=False, reason="no supported inference backend")


# --- NVIDIA -------------------------------------------------------------------


def _nvidia_smi(env: HostEnv) -> tuple[list[dict[str, Any]], str | None]:
    out = env.run(
        [
            "nvidia-smi",
            "--query-gpu=index,name,memory.total,memory.free,pci.bus_id,compute_cap",
            "--format=csv,noheader,nounits",
        ]
    )
    if out is None:
        return [], ("nvidia-smi failed" if env.which("nvidia-smi") else None)
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 6:
            continue
        index, name, total, free, bus, cc = parts[:6]
        total_mb, free_mb = to_float(total), to_float(free)
        gpus.append(
            {
                "index": to_int(index),
                "name": name,
                "memory_gb": round(total_mb / 1024, 1) if total_mb else None,
                "memory_free_gb": round(free_mb / 1024, 1) if free_mb is not None else None,
                "slot": _pci_slot(bus),
                "compute": cc if re.fullmatch(r"\d+\.\d+", cc) else None,
            }
        )
    return gpus, None


def _nvidia_mig(env: HostEnv) -> dict[int, list[dict[str, Any]]]:
    out = env.run(["nvidia-smi", "-L"]) or ""
    instances: dict[int, list[dict[str, Any]]] = {}
    current = None
    for line in out.splitlines():
        gpu = _GPU_LINE.match(line.strip())
        if gpu:
            current = int(gpu.group(1))
            continue
        mig = _MIG_LINE.search(line)
        if mig and current is not None:
            slices, mem, device, uuid = mig.groups()
            instances.setdefault(current, []).append(
                {"profile": f"{slices}g.{mem}gb", "memory_gb": float(mem), "uuid": uuid}
            )
    return instances


def _apply_nvidia(env: HostEnv, devices: list[dict[str, Any]], errors: list[str]) -> list[dict]:
    smi, error = _nvidia_smi(env)
    if error:
        errors.append(error)
    if not smi:
        return devices
    mig = _nvidia_mig(env)
    by_slot = {d.get("_slot"): d for d in devices if d.get("_slot")}
    nvidia_unmatched = [d for d in devices if d["vendor"] == "nvidia" and not d.get("_slot")]
    result = list(devices)
    for gpu in smi:
        target = by_slot.get(gpu["slot"]) if gpu["slot"] else None
        if target is None and nvidia_unmatched:
            target = nvidia_unmatched.pop(0)  # Windows: match in order
        if target is None:  # e.g. WSL: no sysfs device, only nvidia-smi
            target = _device(vendor="nvidia", key=f"nvidia:{gpu['slot'] or gpu['index']}")
            result.append(target)
        target.update(
            name=gpu["name"],
            memory_gb=gpu["memory_gb"] or target["memory_gb"],
            memory_free_gb=gpu["memory_free_gb"],
            compute=gpu["compute"],
            confidence="high",
            source=(target["source"] + " + nvidia-smi").lstrip(" +"),
        )
        if gpu["index"] in mig:  # MIG: each instance is its own device
            result.remove(target)
            for inst in mig[gpu["index"]]:
                result.append(
                    {
                        **target,
                        "key": f"mig:{inst['uuid']}",
                        "name": f"{gpu['name']} MIG {inst['profile']}",
                        "memory_gb": inst["memory_gb"],
                        "memory_free_gb": None,
                        "source": "nvidia-smi -L (MIG)",
                    }
                )
    return result


# --- Linux --------------------------------------------------------------------


def _kfd_targets(env: HostEnv) -> dict[str, str]:
    """PCI slot → gfx target from the AMD KFD topology (works without rocm-smi)."""
    targets: dict[str, str] = {}
    base = "/sys/class/kfd/kfd/topology/nodes"
    for node in env.listdir(base):
        props = env.read(f"{base}/{node}/properties") or ""
        fields = dict(
            (line.split(" ", 1)[0], line.split(" ", 1)[1].strip())
            for line in props.splitlines()
            if " " in line
        )
        version = to_int(fields.get("gfx_target_version"))
        minor = fields.get("drm_render_minor")
        if not version or minor in (None, "0"):
            continue
        slot = _pci_slot(
            _uevent(env.read(f"/sys/class/drm/renderD{minor}/device/uevent")).get("PCI_SLOT_NAME")
        )
        gfx = gfx_from_target_version(version)
        if slot and gfx:
            targets[slot] = gfx
    return targets


def _linux_devices(env: HostEnv, total_ram: float | None, errors: list[str]) -> list[dict]:
    devices = []
    kfd = _kfd_targets(env)
    seen_slots: set[str] = set()
    for card in env.listdir("/sys/class/drm"):
        if not re.fullmatch(r"card\d+", card):
            continue
        path = f"/sys/class/drm/{card}/device"
        ue = _uevent(env.read(f"{path}/uevent"))
        driver = ue.get("DRIVER", "")
        slot = _pci_slot(ue.get("PCI_SLOT_NAME"))
        if slot and slot in seen_slots:
            continue
        vendor_id = to_int((env.read(f"{path}/vendor") or "").strip(), 16)
        device_id = to_int((env.read(f"{path}/device") or "").strip(), 16)
        if vendor_id is not None:
            vendor = PCI_VENDORS.get(vendor_id, "other")
        else:
            vendor = _PLATFORM_DRIVERS.get(driver, "other")
        dev = _device(
            key=f"pci:{slot}" if slot else f"drm:{card}",
            vendor="virtual" if vendor == "virtual" else vendor,
            virtual=vendor == "virtual",
            pci_id=f"{vendor_id:04x}:{device_id:04x}"
            if vendor_id is not None and device_id is not None
            else None,
            name=(env.read(f"{path}/product_name") or "").strip() or None,
            source="/sys/class/drm",
            confidence="medium",
        )
        dev["_slot"] = slot
        if slot:
            seen_slots.add(slot)
        vram = to_int((env.read(f"{path}/mem_info_vram_total") or "").strip())
        gtt = to_int((env.read(f"{path}/mem_info_gtt_total") or "").strip())
        if vendor == "amd":
            gfx = kfd.get(slot or "")
            dev["compute"] = gfx
            integrated = (gfx in _AMD_APU_TARGETS) or (
                gfx is None and vram is not None and vram <= 2 * GB and (gtt or 0) > (vram or 0)
            )
            dev["integrated"] = integrated
            if integrated:
                carve = gb(vram) or 0
                shared = gb(gtt) or 0
                dev.update(
                    unified=True,
                    memory_kind="unified",
                    memory_gb=round(carve + shared, 1) or None,
                    reason=None,
                )
                dev["confidence"] = "medium"
            else:
                dev["memory_gb"] = gb(vram)
                dev["confidence"] = "high" if vram else "low"
        elif vendor == "intel":
            integrated = slot is not None and slot.endswith(":00:02.0")
            dev["integrated"] = integrated
            if integrated:
                dev.update(unified=True, memory_kind="shared", memory_gb=total_ram)
            else:
                lmem = to_int((env.read(f"/sys/class/drm/{card}/lmem_total_bytes") or "").strip())
                dev["memory_gb"] = gb(lmem or vram)
                dev["confidence"] = "medium" if (lmem or vram) else "low"
        elif vendor == "nvidia":
            dev["memory_gb"] = gb(vram)  # nvidia-smi fills this in
            model = (env.read("/proc/device-tree/model") or "").strip("\x00\n ")
            if "jetson" in model.lower() or driver == "tegra":
                dev.update(
                    name=dev["name"] or model,
                    unified=True,
                    integrated=True,
                    memory_kind="unified",
                    memory_gb=total_ram,
                )
        elif vendor in ("broadcom", "arm"):
            dev.update(integrated=True, unified=True, memory_kind="shared")
        if not dev["name"]:
            label = {"amd": "AMD", "intel": "Intel", "nvidia": "NVIDIA"}.get(vendor, vendor.title())
            dev["name"] = f"{label} GPU" + (
                f" [{dev['pci_id']}]" if dev["pci_id"] else f" ({driver})"
            )
        devices.append(dev)
    rocm = env.run(["rocm-smi", "--showproductname", "--json"])
    if rocm:
        try:
            cards = [v for k, v in sorted(json.loads(rocm).items()) if k.startswith("card")]
            amd = [d for d in devices if d["vendor"] == "amd" and not d["integrated"]]
            for dev, info in zip(amd, cards, strict=False):
                series = info.get("Card Series") or info.get("Card series")
                if series and not dev["name"].startswith("AMD GPU"):
                    continue
                if series:
                    dev["name"] = series
                gfx = info.get("GFX Version")
                if gfx and not dev["compute"]:
                    dev["compute"] = gfx
                dev["source"] += " + rocm-smi"
        except (ValueError, AttributeError):
            errors.append("rocm-smi output not understood")
    return devices


# --- Windows ------------------------------------------------------------------


def _reg_bytes(value: Any) -> int | None:
    if isinstance(value, int):
        return value
    if isinstance(value, (bytes, bytearray)) and value:
        return int.from_bytes(bytes(value[:8]), "little")
    return to_int(value)


def _windows_devices(env: HostEnv, total_ram: float | None) -> list[dict]:
    devices = []
    for sub in env.registry_subkeys(_DISPLAY_CLASS):
        if not re.fullmatch(r"\d{4}", sub):
            continue
        values = env.registry_values(f"{_DISPLAY_CLASS}\\{sub}")
        name = str(values.get("DriverDesc") or "").strip()
        if not name:
            continue
        match = _PCI_ID.search(str(values.get("MatchingDeviceId") or ""))
        vendor_id = int(match.group(1), 16) if match else None
        device_id = int(match.group(2), 16) if match else None
        vendor = PCI_VENDORS.get(vendor_id, "other") if vendor_id is not None else "other"
        virtual = vendor == "virtual" or bool(_VIRTUAL_NAME.search(name)) or match is None
        mem = _reg_bytes(values.get("HardwareInformation.qwMemorySize"))
        if mem is None:
            mem = _reg_bytes(values.get("HardwareInformation.MemorySize"))
        dev = _device(
            key=f"win:{vendor_id or 0:04x}:{device_id or 0:04x}:{sub}",
            vendor="virtual" if virtual and vendor in ("other", "virtual") else vendor,
            virtual=virtual,
            name=name,
            pci_id=f"{vendor_id:04x}:{device_id:04x}" if match else None,
            memory_gb=gb(mem),
            source="registry (display class)",
            confidence="high" if mem else "low",
        )
        if vendor == "intel" and not _INTEL_DGPU_NAME.search(name):
            dev.update(integrated=True)
        if vendor == "amd" and _AMD_IGPU_NAME.search(name):
            dev.update(integrated=True)
        if dev["integrated"]:
            carve = gb(mem) or 0
            if carve >= 4:  # a large BIOS carve-out (e.g. Strix Halo) is real dedicated memory
                dev.update(memory_kind="dedicated", unified=True, confidence="medium")
            else:  # Windows lets an iGPU use up to half of system RAM
                shared = round((total_ram or 0) / 2, 1) or None
                dev.update(
                    memory_kind="shared",
                    unified=True,
                    memory_gb=shared,
                    confidence="low",
                    reason="shared with system RAM (up to half, estimated)",
                )
        devices.append(dev)
    return devices


# --- macOS --------------------------------------------------------------------


def _mac_working_set(env: HostEnv, memsize: int | None) -> tuple[float | None, str]:
    wired = to_int((env.run(["sysctl", "-n", "iogpu.wired_limit_mb"]) or "").strip())
    if wired:
        return round(wired / 1024, 1), "iogpu.wired_limit_mb (set on this Mac)"
    if not memsize:
        return None, "unknown"
    share = 2 / 3 if memsize <= 36 * GB else 3 / 4
    return round(memsize * share / GB, 1), "estimated Metal working-set limit"


def _mac_devices(env: HostEnv) -> list[dict]:
    devices = []
    memsize = to_int((env.run(["sysctl", "-n", "hw.memsize"]) or "").strip())
    raw = env.run(["system_profiler", "-json", "SPDisplaysDataType"])
    try:
        entries = json.loads(raw).get("SPDisplaysDataType", []) if raw else []
    except ValueError:
        entries = []
    for index, entry in enumerate(entries):
        name = entry.get("sppci_model") or entry.get("_name") or "GPU"
        vendor_text = str(entry.get("spdisplays_vendor") or entry.get("sppci_vendor") or "").lower()
        if "apple" in vendor_text or name.startswith("Apple"):
            working, how = _mac_working_set(env, memsize)
            devices.append(
                _device(
                    key=f"apple:{index}",
                    vendor="apple",
                    name=name
                    + (f" ({entry['sppci_cores']}-core GPU)" if entry.get("sppci_cores") else ""),
                    memory_gb=working,
                    memory_kind="unified",
                    unified=True,
                    integrated=True,
                    confidence="medium" if "estimated" in how else "high",
                    source=f"system_profiler + sysctl ({how})",
                )
            )
            continue
        vendor = (
            "amd"
            if "amd" in vendor_text or "ati" in vendor_text
            else (
                "intel"
                if "intel" in vendor_text
                else "nvidia"
                if "nvidia" in vendor_text
                else "other"
            )
        )
        vram_text = entry.get("spdisplays_vram") or entry.get("spdisplays_vram_shared") or ""
        match = re.match(r"(\d+(?:\.\d+)?)\s*(GB|MB)", str(vram_text))
        mem = None
        if match:
            mem = float(match.group(1)) / (1024 if match.group(2) == "MB" else 1)
        devices.append(
            _device(
                key=f"mac:{index}",
                vendor=vendor,
                name=name,
                memory_gb=round(mem, 1) if mem else None,
                integrated="spdisplays_vram_shared" in entry,
                memory_kind="shared" if "spdisplays_vram_shared" in entry else "dedicated",
                confidence="medium",
                source="system_profiler",
            )
        )
    return devices


def probe_gpus(env: HostEnv, total_ram_gb: float | None) -> ProbeResult:
    errors: list[str] = []
    try:
        if env.system == "Linux":
            devices = _linux_devices(env, total_ram_gb, errors)
            source = "/sys/class/drm"
        elif env.system == "Windows":
            devices = _windows_devices(env, total_ram_gb)
            source = "registry"
        elif env.system == "Darwin":
            devices = _mac_devices(env)
            source = "system_profiler"
        else:
            devices, source = [], "none"
        if env.system != "Darwin":
            devices = _apply_nvidia(env, devices, errors)
    except Exception as exc:
        return ProbeResult(value=[], confidence="low", source="error", error=str(exc)[:200])
    for dev in devices:
        dev.pop("_slot", None)
        _decide_backend(dev, env.system)
        if dev["memory_gb"] is None and not dev["virtual"]:
            dev["confidence"] = "low"
    # stable order: usable discrete GPUs first, virtual adapters last
    devices.sort(key=lambda d: (d["virtual"], d["integrated"], -(d["memory_gb"] or 0)))
    if devices and all(d["confidence"] == "high" for d in devices):
        confidence = "high"
    else:
        confidence = "medium"  # includes "no GPU found": absence is never certain
    return ProbeResult(
        value=devices,
        confidence=confidence,
        source=source,
        error="; ".join(errors) or None,
    )
