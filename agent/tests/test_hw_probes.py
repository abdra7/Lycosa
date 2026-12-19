"""Smart hardware detection on recorded machines (Sprint 17 Phase B).

Each fixture under tests/fixtures/hw is one machine: sysfs/proc files, command
outputs, registry keys, psutil numbers. The fixtures are built from each
tool's documented output format; the probes run the same code on every OS.
"""

from pathlib import Path

import pytest

from lycosa_agent.hwprofile import collect_profile
from lycosa_agent.probes import FixtureEnv, collect_v2
from lycosa_agent.probes.cpu import simd_level
from lycosa_agent.probes.env import HostEnv
from lycosa_agent.probes.gpu import gfx_from_target_version

FIXTURES = Path(__file__).parent / "fixtures" / "hw"
OLLAMA = "http://localhost:11434"


def profile(name: str) -> dict:
    return collect_v2(OLLAMA, env=FixtureEnv.load(FIXTURES / f"{name}.json"))


def gpus(p: dict, *, real: bool = True) -> list[dict]:
    return [g for g in p["gpus"] if not (real and g["virtual"])]


def test_every_fixture_produces_a_complete_v2_profile() -> None:
    names = sorted(f.stem for f in FIXTURES.glob("*.json"))
    assert len(names) >= 15
    for name in names:
        p = profile(name)
        assert p["schema"] == "hardware_profile.v2", name
        for key in ("cpu", "memory", "gpus", "npus", "disk", "runtime", "probes", "host"):
            assert key in p, (name, key)
        for probe in p["probes"].values():
            assert probe["confidence"] in ("high", "medium", "low"), name
        for gpu in p["gpus"]:
            assert gpu["key"], name
            assert gpu["memory_gb"] is None or gpu["memory_gb"] > 0, name  # unknown ≠ zero
            assert gpu["backend"] in ("cuda", "rocm", "metal", "vulkan", "none"), name


def test_cpu_only_machine() -> None:
    p = profile("cpu_only_linux")
    assert p["gpus"] == []
    assert p["probes"]["gpus"]["confidence"] == "medium"  # absence is never certain
    assert p["cpu"]["simd"] == "avx2"
    assert p["cpu"]["physical_cores"] == 8
    assert p["memory"]["total_gb"] == 16.0


def test_unknown_gpu_is_listed_with_unknown_memory() -> None:
    (gpu,) = gpus(profile("unknown_gpu_linux"))
    assert gpu["vendor"] == "other"
    assert gpu["pci_id"] == "1ed5:0301"
    assert gpu["memory_gb"] is None
    assert gpu["confidence"] == "low"
    assert gpu["usable_by_ollama"] is False
    assert gpu["reason"]


def test_apple_silicon_unified_memory_uses_the_metal_working_set() -> None:
    p = profile("apple_m3_max")
    (gpu,) = p["gpus"]
    assert gpu["vendor"] == "apple" and gpu["backend"] == "metal"
    assert gpu["unified"] is True and gpu["memory_kind"] == "unified"
    assert gpu["memory_gb"] == 48.0  # 3/4 of 64 GB
    assert gpu["confidence"] == "medium"
    assert "40-core" in gpu["name"]
    assert p["npus"][0]["name"] == "Apple Neural Engine"
    assert p["cpu"]["simd"] == "neon"


def test_apple_custom_wired_limit_wins() -> None:
    (gpu,) = profile("apple_custom_wired_limit")["gpus"]
    assert gpu["memory_gb"] == 56.0
    assert gpu["confidence"] == "high"


def test_amd_apu_is_unified_and_uses_vulkan() -> None:
    (gpu,) = gpus(profile("amd_apu_linux"))
    assert gpu["compute"] == "gfx1103"
    assert gpu["integrated"] and gpu["unified"]
    assert gpu["memory_gb"] == 15.5  # carve-out 0.5 + GTT 15
    assert gpu["backend"] == "vulkan" and gpu["usable_by_ollama"] is True


def test_strix_halo_large_carve_out_counts_as_dedicated() -> None:
    (gpu,) = gpus(profile("strix_halo_windows"))
    assert gpu["integrated"] is True
    assert gpu["memory_kind"] == "dedicated"
    assert gpu["memory_gb"] == 64.0
    assert gpu["unified"] is True  # comes out of system RAM


def test_nvidia_plus_intel_igpu_on_windows() -> None:
    p = profile("nvidia_igpu_windows")
    real = gpus(p)
    assert [g["vendor"] for g in real] == ["nvidia", "intel"]
    nvidia, intel = real
    assert nvidia["memory_gb"] == 12.0 and nvidia["compute"] == "8.9"
    assert nvidia["backend"] == "cuda" and nvidia["confidence"] == "high"
    assert intel["integrated"] and intel["memory_kind"] == "shared"
    assert intel["memory_gb"] == 16.0  # up to half of 32 GB, estimated
    assert intel["confidence"] == "low"
    basic = [g for g in p["gpus"] if g["virtual"]]
    assert basic and basic[0]["usable_by_ollama"] is False
    assert p["runtime"]["ollama"]["version"] == "0.13.0"
    assert p["runtime"]["ollama"]["loaded"][0]["on_gpu"] is True
    assert p["cpu"]["simd"] == "avx2"
    assert p["cpu"]["model"].startswith("13th Gen Intel")


def test_windows_legacy_binary_memory_size() -> None:
    nvidia = gpus(profile("windows_old_registry_dword"))[0]
    assert nvidia["memory_gb"] == 12.0  # nvidia-smi corrects the 4 GB-capped value


def test_two_vendors_are_never_pooled() -> None:
    p = profile("two_vendors_linux")
    nvidia, amd = gpus(p)
    assert (nvidia["vendor"], nvidia["backend"], nvidia["memory_gb"]) == ("nvidia", "cuda", 24.0)
    assert (amd["vendor"], amd["backend"], amd["memory_gb"]) == ("amd", "rocm", 24.0)
    assert amd["compute"] == "gfx1100"
    assert nvidia["key"] == "pci:0000:01:00.0"


def test_wsl_with_cgroup_limit_and_nvidia_only_from_smi() -> None:
    p = profile("wsl_cgroup")
    assert p["host"]["virtualization"] == "wsl"
    assert p["memory"]["total_gb"] == 8.0
    assert p["memory"]["available_gb"] == 6.0
    assert p["memory"]["limit_gb"] == 8.0
    (gpu,) = p["gpus"]
    assert gpu["name"] == "NVIDIA GeForce RTX 4090" and gpu["backend"] == "cuda"


def test_container_cgroup_v1() -> None:
    p = profile("container_cgroup_v1")
    assert p["host"]["virtualization"] == "container"
    assert p["memory"]["total_gb"] == 4.0
    assert p["memory"]["available_gb"] == 3.0


def test_low_disk_measures_the_model_store() -> None:
    disk = profile("low_disk")["disk"]
    assert disk["path"] == "/data/models"
    assert disk["free_gb"] == 3.0


def test_memory_pressure_and_zram() -> None:
    p = profile("memory_pressure")
    assert p["memory"]["pressure"] is True
    assert p["memory"]["zram"] is True
    assert p["memory"]["swap_counted"] is False
    assert any("free right now" in n for n in p["notes"])


def test_mig_instances_are_separate_devices() -> None:
    p = profile("mig_a100")
    names = sorted((g["name"], g["memory_gb"]) for g in p["gpus"])
    assert names == [
        ("NVIDIA A100-SXM4-80GB MIG 2g.20gb", 20.0),
        ("NVIDIA A100-SXM4-80GB MIG 3g.40gb", 40.0),
    ]
    assert all(g["key"].startswith("mig:MIG-") for g in p["gpus"])
    assert p["cpu"]["sockets"] == 2 and p["cpu"]["numa_nodes"] == 2


def test_old_nvidia_gpu_is_shown_but_not_usable() -> None:
    (gpu,) = profile("old_nvidia_linux")["gpus"]
    assert gpu["compute"] == "3.0"
    assert gpu["usable_by_ollama"] is False
    assert "5.0" in gpu["reason"]


def test_intel_core_ultra_igpu_and_npu() -> None:
    p = profile("intel_npu_windows")
    (gpu,) = p["gpus"]
    assert gpu["integrated"] is True  # "Arc(TM) Graphics" without a model number
    (npu,) = p["npus"]
    assert npu["name"] == "Intel(R) AI Boost" and npu["used_by_runtimes"] is False


def test_raspberry_pi() -> None:
    p = profile("raspberry_pi5")
    assert p["cpu"]["model"].startswith("Raspberry Pi 5")
    assert p["cpu"]["simd"] == "neon"
    assert all(g["vendor"] == "broadcom" and g["usable_by_ollama"] is False for g in p["gpus"])


def test_intel_mac_gpus_are_not_used() -> None:
    p = profile("intel_mac")
    assert {g["vendor"] for g in p["gpus"]} == {"amd", "intel"}
    assert all(g["usable_by_ollama"] is False for g in p["gpus"])
    assert p["cpu"]["simd"] == "avx2"
    assert p["npus"] == []


def test_jetson_is_unified_cuda() -> None:
    (gpu,) = profile("jetson_orin")["gpus"]
    assert gpu["vendor"] == "nvidia" and gpu["unified"] and gpu["backend"] == "cuda"
    assert gpu["memory_gb"] == 64.0


def test_riscv_vector_extension() -> None:
    cpu = profile("riscv_board")["cpu"]
    assert cpu["arch"] == "riscv64" and cpu["simd"] == "rvv"


@pytest.mark.parametrize(
    ("version", "gfx"),
    [(110000, "gfx1100"), (90010, "gfx90a"), (100300, "gfx1030"), (110501, "gfx1151")],
)
def test_gfx_target_names(version: int, gfx: str) -> None:
    assert gfx_from_target_version(version) == gfx


def test_simd_levels() -> None:
    assert simd_level("x86_64", {"avx", "avx2", "avx512f"}) == "avx512"
    assert simd_level("x86_64", set()) == "none"
    assert simd_level("arm64", set()) == "neon"


def test_v1_fields_only_carry_dedicated_usable_gpus() -> None:
    env = FixtureEnv.load(FIXTURES / "nvidia_igpu_windows.json")
    p = collect_profile(OLLAMA, env=env)
    assert p["gpus"] == [{"model": "NVIDIA GeForce RTX 4070", "vram_gb": 12.0}]
    assert p["v2"]["schema"] == "hardware_profile.v2"
    assert p["runtimes"][0]["models"] == ["llama3.2:3b"]
    apple = collect_profile(OLLAMA, env=FixtureEnv.load(FIXTURES / "apple_m3_max.json"))
    assert apple["gpus"] == []  # unified memory is not v1 "VRAM"
    unknown = collect_profile(OLLAMA, env=FixtureEnv.load(FIXTURES / "unknown_gpu_linux.json"))
    assert unknown["gpus"] == []


def test_a_crashing_probe_reports_an_error_instead_of_failing() -> None:
    class Broken(FixtureEnv):
        def registry_subkeys(self, key: str) -> list[str]:
            raise RuntimeError("registry exploded")

    env = Broken.load(FIXTURES / "nvidia_igpu_windows.json")
    p = collect_v2(OLLAMA, env=env)
    assert p["probes"]["gpus"]["confidence"] == "low"
    assert "exploded" in p["probes"]["gpus"]["error"]
    assert p["gpus"] == []


def test_live_host_probe_runs() -> None:
    p = collect_v2("http://localhost:1", refresh=True)
    assert p["cpu"]["logical_cores"] >= 1
    assert p["memory"]["total_gb"] > 0
    assert isinstance(HostEnv().system, str)


def test_backend_copies_of_the_v2_profiles_are_current() -> None:
    import json

    from tests.export_hw_v2 import EXPORT, exported

    if not EXPORT.exists():
        pytest.skip("backend tree not checked out")
    for path in sorted(FIXTURES.glob("*.json")):
        saved = json.loads((EXPORT / path.name).read_text(encoding="utf-8"))
        assert saved == json.loads(json.dumps(exported(path.stem))), (
            f"{path.name}: run `python tests/export_hw_v2.py` from agent/"
        )
