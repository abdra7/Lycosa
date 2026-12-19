"""Catalog v2 schema (Sprint 17 Phase C), checked when the catalog is loaded:
every entry has sizes per quantization, the architecture the fit estimate
needs, and only official links (validated by app.services.official_links)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.official_links import huggingface_file_url, ollama_model_url

UseCase = Literal["chat", "coding", "vision", "reasoning"]


class AttentionGroup(BaseModel):
    """Layers that keep a KV cache with the same shape. `window` marks
    sliding-window layers, whose cache never grows past the window."""

    model_config = ConfigDict(extra="forbid")

    layers: int = Field(ge=1, le=256)
    kv_heads: int = Field(ge=1, le=256)
    head_dim: int = Field(ge=16, le=1024)
    window: int | None = Field(default=None, ge=16)


class Architecture(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layers: int = Field(ge=1, le=256)
    attention: list[AttentionGroup] = Field(min_length=1)
    max_context: int = Field(ge=2048, le=10_000_000)

    @model_validator(mode="after")
    def _kv_layers_fit(self) -> Architecture:
        if sum(g.layers for g in self.attention) > self.layers:
            raise ValueError("attention groups have more layers than the model")
        return self


class Quant(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quant: str = Field(pattern=r"^[A-Za-z0-9_]{2,16}$")
    tag: str
    size_gb: float = Field(gt=0, le=1000)  # Ollama's listed size (decimal GB)

    @field_validator("tag")
    @classmethod
    def _official_tag(cls, tag: str) -> str:
        ollama_model_url(tag)  # raises on anything that isn't an Ollama library tag
        return tag


class HuggingFaceFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str
    revision: str = Field(pattern=r"^[0-9a-f]{40}$")  # pinned commit
    file: str

    @model_validator(mode="after")
    def _official_file(self) -> HuggingFaceFile:
        huggingface_file_url(self.repo, self.revision, self.file)
        return self


class Verified(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sources: list[str] = Field(min_length=1)
    checked: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")

    @field_validator("sources")
    @classmethod
    def _https(cls, sources: list[str]) -> list[str]:
        for url in sources:
            if not re.match(r"^https://(ollama\.com|huggingface\.co|docs\.ollama\.com)/", url):
                raise ValueError(f"source must be an official page: {url}")
        return sources


class CatalogModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9.\-]{1,63}$")
    name: str = Field(min_length=1, max_length=80)
    family: str = Field(min_length=1, max_length=40)
    params_b: float = Field(gt=0, le=2000)
    active_params_b: float | None = Field(default=None, gt=0)
    use_cases: list[UseCase] = Field(min_length=1)
    quality: int = Field(ge=1, le=10)
    tools: bool
    vision: bool
    thinking: bool = False
    license: str = Field(min_length=1, max_length=80)
    architecture: Architecture
    quants: list[Quant] = Field(min_length=1)
    huggingface: HuggingFaceFile | None = None
    note: str = Field(default="", max_length=200)
    verified: Verified

    @model_validator(mode="after")
    def _consistent(self) -> CatalogModel:
        if self.active_params_b is not None and self.active_params_b > self.params_b:
            raise ValueError("active parameters exceed total parameters")
        if self.vision and "vision" not in self.use_cases:
            self.use_cases.append("vision")
        if len({q.tag for q in self.quants}) != len(self.quants):
            raise ValueError("duplicate quant tags")
        return self


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_: Literal[2] = Field(alias="schema")
    checked: str
    methodology: str
    models: list[CatalogModel] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> Catalog:
        ids = [m.id for m in self.models]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate model ids")
        return self
