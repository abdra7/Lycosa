"""Per-node LLM recommendations: hardware profile in, ranked model list out.

Rule-based and transparent like the role recommender (ADR-010): the catalog in
config/llm_catalog.yml declares what each model needs; this module decides
what a given node can run (GPU first, CPU fallback), why, and which runnable
model per use case is the best pick.
"""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from app.schemas.hardware import NodeHardwareOut
from app.schemas.model_catalog import Catalog
from app.services.model_fit import SPEED_RANK, VERDICT_RANK, estimate, machine_from
from app.services.official_links import (
    RUNTIME_DOWNLOADS,
    huggingface_file_url,
    ollama_model_url,
)

_CATALOG_PATH = Path(__file__).parents[2] / "config" / "llm_catalog.yml"


class ModelRecommendation(BaseModel):
    model: str
    params_b: float
    use_case: str  # general | coding | vision
    runnable: bool
    runs_on: str | None  # "gpu" | "cpu" | None when not runnable
    recommended: bool  # best runnable model of its use case
    installed: bool
    reason: str
    download_url: str  # the model's official download page (Lycosa never installs)


@lru_cache
def _load_catalog() -> list[dict[str, Any]]:
    with open(_CATALOG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)["models"]


def recommend_models(
    *,
    ram_gb: float | None,
    gpu_vram_gb: float | None,
    installed_models: set[str] | None = None,
) -> list[ModelRecommendation]:
    """Rank the catalog for a node. `gpu_vram_gb` is the largest single card's
    VRAM (None/0 = CPU-only); `installed_models` are Ollama tags already on
    the node so the UI can show install state."""
    ram = ram_gb or 0.0
    vram = gpu_vram_gb or 0.0
    installed = installed_models or set()

    results: list[ModelRecommendation] = []
    for entry in _load_catalog():
        min_vram = float(entry["min_vram_gb"])
        min_ram = float(entry["min_ram_gb"])
        if vram >= min_vram:
            runs_on = "gpu"
            reason = f"fits in GPU VRAM ({vram:g} GB ≥ {min_vram:g} GB needed)"
        elif ram >= min_ram:
            runs_on = "cpu"
            reason = (
                f"runs CPU-only in RAM ({ram:g} GB ≥ {min_ram:g} GB needed) — "
                "slower than GPU inference"
            )
        else:
            runs_on = None
            reason = (
                f"needs {min_vram:g} GB GPU VRAM or {min_ram:g} GB RAM — "
                f"this node has {vram:g} GB VRAM / {ram:g} GB RAM"
            )
        results.append(
            ModelRecommendation(
                model=entry["name"],
                params_b=float(entry["params_b"]),
                use_case=entry["use_case"],
                runnable=runs_on is not None,
                runs_on=runs_on,
                recommended=False,  # decided below
                installed=entry["name"] in installed,
                reason=f"{reason}. {entry['note']}",
                download_url=ollama_model_url(entry["name"]),
            )
        )

    # best runnable model per use case = the largest one; GPU beats CPU on ties
    best_by_use_case: dict[str, ModelRecommendation] = {}
    for rec in results:
        if not rec.runnable:
            continue
        current = best_by_use_case.get(rec.use_case)
        if (
            current is None
            or rec.params_b > current.params_b
            or (
                rec.params_b == current.params_b
                and rec.runs_on == "gpu"
                and current.runs_on == "cpu"
            )
        ):
            best_by_use_case[rec.use_case] = rec
    for rec in best_by_use_case.values():
        rec.recommended = True

    # recommended picks first, then runnable big→small, then the rest big→small
    results.sort(key=lambda r: (not r.recommended, not r.runnable, -r.params_b))
    return results


# --- v2: best models for this computer (Sprint 17 Phase C) ----------------------

V2_CONTEXTS = (4096, 8192, 16384, 32768, 131072)
DEFAULT_CONTEXT = 4096  # Ollama's default below 24 GB of VRAM (docs.ollama.com)
V2_USE_CASES = ("chat", "coding", "vision", "reasoning")


@lru_cache
def load_catalog_v2() -> Catalog:
    """Catalog v2, validated (raises on a bad entry, so startup fails loudly)."""
    with open(_CATALOG_PATH, encoding="utf-8") as f:
        return Catalog.model_validate(yaml.safe_load(f)["catalog_v2"])


class FitAlternative(BaseModel):
    quant: str
    tag: str
    size_gb: float
    verdict: str
    memory_high_gb: float


class ModelLinks(BaseModel):
    ollama: str
    huggingface: str | None = None
    huggingface_download: str | None = None


class ModelRecommendationV2(BaseModel):
    id: str
    name: str
    family: str
    params_b: float
    active_params_b: float | None
    use_cases: list[str]
    tools: bool
    vision: bool
    thinking: bool
    license: str
    quality: int
    note: str
    quant: str
    tag: str
    size_gb: float
    verdict: str  # gpu | partial | cpu | no
    speed: str | None  # fast | usable | slow
    memory_low_gb: float
    memory_high_gb: float
    weights_gb: float
    kv_cache_gb: float
    context: int
    gpu_layers: int
    total_layers: int
    disk_ok: bool | None
    why: str
    warnings: list[str]
    links: ModelLinks
    installed: bool
    top_pick_for: list[str]
    alternatives: list[FitAlternative]
    confidence: str
    uses_your_settings: bool
    checked: str


class MachineSummary(BaseModel):
    gpu_backend: str | None
    gpu_devices: list[str]
    gpu_usable_gb: float | None
    gpu_unified: bool
    ram_gb: float
    ram_usable_gb: float
    available_ram_gb: float | None
    disk_free_gb: float | None
    confidence: str
    uses_your_settings: bool


class ProgramAdvice(BaseModel):
    """A program this computer has, and what it takes a model from: Ollama's
    library, a GGUF file, or nothing in Lycosa's list."""

    id: str
    label: str
    takes: Literal["ollama", "gguf", "none"]


class RecommendationsV2(BaseModel):
    node_id: str
    context: int
    use_case: str | None
    machine: MachineSummary
    top_picks: dict[str, str]
    models: list[ModelRecommendationV2]
    ollama_installed: bool
    runtime_downloads: dict[str, str]
    notes: list[str]
    catalog_checked: str
    # the programs it has, running or not; empty = none that Lycosa knows
    programs: list[ProgramAdvice] = []


def _installed(tag: str, installed: set[str]) -> bool:
    family, _, variant = tag.partition(":")
    base = f"{family}:{variant.split('-', 1)[0]}"
    return tag in installed or base in installed


# programs that load a GGUF file (each program's own documentation, 2026-12-24)
_LOAD_GGUF = frozenset({"lmstudio", "llamacpp", "localai", "jan"})


def program_advice(programs: list[dict[str, Any]]) -> list[ProgramAdvice]:
    """From what the computer's agent reports (`node_models.programs`)."""
    advice: dict[str, ProgramAdvice] = {}
    for program in programs:
        kind = program.get("kind") or program["name"]
        takes: Literal["ollama", "gguf", "none"] = (
            "ollama" if kind == "ollama" else "gguf" if kind in _LOAD_GGUF else "none"
        )
        advice.setdefault(kind, ProgramAdvice(id=kind, label=program["label"], takes=takes))
    return list(advice.values())


def recommend_v2(
    hw: NodeHardwareOut,
    *,
    context: int = DEFAULT_CONTEXT,
    use_case: str | None = None,
    programs: list[ProgramAdvice] | None = None,
) -> RecommendationsV2:
    catalog = load_catalog_v2()
    machine = machine_from(hw)
    installed = set(hw.runtime.ollama.models)
    results: list[ModelRecommendationV2] = []
    for model in catalog.models:
        fits = [estimate(model, q, machine, context) for q in model.quants]
        base = fits[0]  # the catalog lists the default (Q4-class) quant first
        hf = model.huggingface
        hf_page = hf_download = None
        if hf:
            hf_page = huggingface_file_url(hf.repo, hf.revision, hf.file)
            hf_download = hf_page.replace("/blob/", "/resolve/", 1) + "?download=true"
        results.append(
            ModelRecommendationV2(
                id=model.id,
                name=model.name,
                family=model.family,
                params_b=model.params_b,
                active_params_b=model.active_params_b,
                use_cases=list(model.use_cases),
                tools=model.tools,
                vision=model.vision,
                thinking=model.thinking,
                license=model.license,
                quality=model.quality,
                note=model.note,
                quant=base.quant.quant,
                tag=base.quant.tag,
                size_gb=base.quant.size_gb,
                verdict=base.verdict,
                speed=base.speed,
                memory_low_gb=base.low_gib,
                memory_high_gb=base.high_gib,
                weights_gb=base.weights_gib,
                kv_cache_gb=base.kv_gib,
                context=base.context,
                gpu_layers=base.gpu_layers,
                total_layers=base.total_layers,
                disk_ok=base.disk_ok,
                why=base.why,
                warnings=base.warnings,
                links=ModelLinks(
                    ollama=ollama_model_url(base.quant.tag),
                    huggingface=hf_page,
                    huggingface_download=hf_download,
                ),
                installed=any(_installed(q.tag, installed) for q in model.quants),
                top_pick_for=[],
                alternatives=[
                    FitAlternative(
                        quant=f.quant.quant,
                        tag=f.quant.tag,
                        size_gb=f.quant.size_gb,
                        verdict=f.verdict,
                        memory_high_gb=f.high_gib,
                    )
                    for f in fits[1:]
                ],
                confidence=machine.confidence,
                uses_your_settings=machine.uses_your_settings,
                checked=model.verified.checked,
            )
        )

    def rank(rec: ModelRecommendationV2) -> tuple:
        return (
            VERDICT_RANK[rec.verdict],
            SPEED_RANK.get(rec.speed or "slow", 3),
            -rec.quality,
            -rec.params_b,
        )

    top_picks: dict[str, str] = {}
    for case in V2_USE_CASES:
        candidates = [r for r in results if case in r.use_cases and r.verdict != "no"]
        quick = [r for r in candidates if r.speed in ("fast", "usable")]
        if not candidates:
            continue
        if quick:  # the best quality at a usable speed; a full GPU fit counts two tiers up
            best = min(
                quick,
                key=lambda r: (
                    -(r.quality + (2 if r.verdict == "gpu" else 0)),
                    VERDICT_RANK[r.verdict],
                    -r.params_b,
                ),
            )
        else:  # everything is slow here: the quickest of what runs
            best = min(
                candidates,
                key=lambda r: (VERDICT_RANK[r.verdict], r.active_params_b or r.params_b, r.id),
            )
        best.top_pick_for.append(case)
        top_picks[case] = best.id

    results.sort(key=lambda r: (not r.top_pick_for, *rank(r)))
    if use_case:
        results = [r for r in results if use_case in r.use_cases]
    pool = machine.pool
    ollama = hw.runtime.ollama
    return RecommendationsV2(
        node_id=hw.node_id,
        context=context,
        use_case=use_case,
        machine=MachineSummary(
            gpu_backend=pool.backend if pool else None,
            gpu_devices=pool.names if pool else [],
            gpu_usable_gb=pool.usable_gib if pool else None,
            gpu_unified=bool(pool and pool.unified),
            ram_gb=machine.ram_gib,
            ram_usable_gb=machine.ram_usable_gib,
            available_ram_gb=machine.available_gib,
            disk_free_gb=machine.disk_free_gib,
            confidence=machine.confidence,
            uses_your_settings=machine.uses_your_settings,
        ),
        top_picks=top_picks,
        models=results,
        ollama_installed=ollama.installed,
        runtime_downloads={} if ollama.installed else dict(RUNTIME_DOWNLOADS),
        programs=programs or [],
        notes=machine.notes,
        catalog_checked=catalog.checked,
    )
