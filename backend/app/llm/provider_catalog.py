"""The provider catalog as data (Sprint 17 Phase D, ADR-051).

`config/llm_providers.yml` lists every provider Lycosa can call. It is read
once and validated here; any bad entry raises, so the controller refuses to
start with a broken catalog instead of offering a provider that cannot work.

What the schema enforces, beyond types:
- ids are unique, short and safe to use as account keys;
- the adapter is one of the implemented wire formats (no code paths from data);
- cloud and aggregator endpoints are HTTPS and fixed or one of the provider's
  documented choices (each choice must match a documented pattern), so a key
  can never be sent to a host the user typed; only local runtimes take a URL;
- local runtimes default to this computer (loopback);
- docs, key and data-policy pages are plain https URLs (the desktop opens
  them only through its provider-page allowlist);
- every entry records where and when its endpoint was checked.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.llm.errors import EndpointNotAllowedError
from app.llm.netpolicy import validate_base_url
from app.llm.spec import AuthMethod, BaseUrlMode, ProviderGroup, ProviderKind, ProviderSpec
from app.llm.types import LLMCapabilities

CATALOG_PATH = Path(__file__).parents[2] / "config" / "llm_providers.yml"
SUPPORTED_VERSION = 1

# the wire formats implemented in app/llm/adapters (names, not import paths:
# data can pick one but never name arbitrary code)
ADAPTERS = frozenset(
    {
        "OpenAIAdapter",
        "OpenAICompatibleAdapter",
        "DeepSeekAdapter",
        "QwenAdapter",
        "XAIAdapter",
        "GlmPlanAdapter",
        "ZaiAdapter",
        "MistralAdapter",
        "OpenRouterAdapter",
        "LMStudioAdapter",
        "VLLMAdapter",
        "OpenCodeZenAdapter",
        "AnthropicAdapter",
        "ClaudeSubscriptionAdapter",
        "GeminiAdapter",
        "OllamaAdapter",
        "ChatGPTPlanAdapter",
    }
)

_ID = r"^[a-z][a-z0-9_]{1,39}$"  # accounts store it (max 40 chars)
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})
_PLACEHOLDER = re.compile(r"\{[A-Za-z]+\}")


def _https_page(url: str) -> str:
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username
        or parts.password
        or parts.port
        or parts.fragment
        or ".." in parts.path
        or len(url) > 300
        or any(ord(c) < 33 for c in url)
    ):
        raise ValueError(f"not a plain https page: {url!r}")
    return url


class Verified(BaseModel):
    """Where the base URL was read in the provider's own docs, and when."""

    model_config = ConfigDict(extra="forbid")

    source: list[str] = Field(min_length=1, max_length=4)
    date: date

    @field_validator("source", mode="before")
    @classmethod
    def _one_or_many(cls, value: object) -> object:
        return [value] if isinstance(value, str) else value

    @field_validator("source")
    @classmethod
    def _pages(cls, value: list[str]) -> list[str]:
        return [_https_page(u) for u in value]


class ProviderEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=_ID)
    display_name: str = Field(min_length=2, max_length=80)
    kind: ProviderKind
    group: ProviderGroup
    adapter: str
    default_base_url: str = Field(max_length=255)
    base_url_mode: BaseUrlMode
    auth_methods: list[AuthMethod] = Field(min_length=1, max_length=4)
    capabilities: LLMCapabilities
    docs_url: str
    key_url: str | None = None
    official_base_urls: list[str] = Field(default_factory=list, max_length=8)
    official_base_url_patterns: list[str] = Field(default_factory=list, max_length=8)
    subscription_note: str | None = Field(default=None, max_length=600)
    notes: list[str] = Field(default_factory=list, max_length=6)
    data_notice: str | None = Field(default=None, max_length=400)
    data_source: str | None = None
    personal_only: bool = False
    # ask for usage in streamed replies (stream_options.include_usage) where
    # the server documents it; non-streamed replies always carry usage
    stream_usage: bool = False
    # a local router whose models may be somebody else's servers: never counted
    # as local (Sprint 18, phase 3b)
    forwards: bool = False
    verified: Verified

    @field_validator("adapter")
    @classmethod
    def _known_adapter(cls, value: str) -> str:
        if value not in ADAPTERS:
            raise ValueError(f"unknown adapter {value!r}")
        return value

    @field_validator("docs_url", "key_url", "data_source")
    @classmethod
    def _pages(cls, value: str | None) -> str | None:
        return None if value is None else _https_page(value)

    @field_validator("notes")
    @classmethod
    def _short_notes(cls, value: list[str]) -> list[str]:
        if any(not n.strip() or len(n) > 400 for n in value):
            raise ValueError("notes must be non-empty and at most 400 characters")
        return value

    @field_validator("official_base_url_patterns")
    @classmethod
    def _anchored_https_patterns(cls, value: list[str]) -> list[str]:
        for pattern in value:
            re.compile(pattern)
            if not pattern.startswith(r"https://"):
                raise ValueError(f"pattern must start with https://: {pattern!r}")
        return value

    @model_validator(mode="after")
    def _endpoint_rules(self) -> ProviderEntry:
        hosted = self.kind in (ProviderKind.CLOUD, ProviderKind.AGGREGATOR)
        if hosted and self.base_url_mode == BaseUrlMode.USER:
            raise ValueError("a hosted provider's endpoint must be fixed or an official choice")
        if self.base_url_mode != BaseUrlMode.USER:
            try:
                validate_base_url(self.default_base_url, allow_http=False)
            except EndpointNotAllowedError as exc:
                raise ValueError(f"default_base_url: {exc}") from None
            if self.default_base_url != self.default_base_url.rstrip("/"):
                raise ValueError("default_base_url must not end with /")
        if self.base_url_mode == BaseUrlMode.OFFICIAL_CHOICE:
            if not self.official_base_url_patterns:
                raise ValueError("an official choice needs official_base_url_patterns")
            patterns = self.official_base_url_patterns

            def matches(url: str) -> bool:
                return any(re.fullmatch(p, url) for p in patterns)

            if not matches(self.default_base_url):
                raise ValueError("default_base_url matches none of the official patterns")
            for url in self.official_base_urls:
                if not _PLACEHOLDER.search(url) and not matches(url):
                    raise ValueError(f"official choice {url!r} matches no pattern")
        elif self.official_base_url_patterns:
            raise ValueError("official_base_url_patterns only apply to an official choice")
        if self.kind == ProviderKind.LOCAL:
            host = urlsplit(self.default_base_url).hostname or ""
            if host not in _LOOPBACK_HOSTS:
                raise ValueError("a local runtime defaults to this computer (loopback)")
        if self.kind in (ProviderKind.LOCAL, ProviderKind.COMPATIBLE):
            if self.group != ProviderGroup.NETWORK:
                raise ValueError("local and compatible runtimes belong to the network group")
        elif self.group == ProviderGroup.NETWORK:
            raise ValueError("only local and compatible runtimes belong to the network group")
        if self.kind == ProviderKind.NODE and self.group != ProviderGroup.PLANS:
            raise ValueError("node-run plans belong to the plans group")
        if self.personal_only and self.group != ProviderGroup.PLANS:
            raise ValueError("personal_only is for subscription plans")
        if (self.data_notice is None) != (self.data_source is None):
            raise ValueError("a data notice needs the page that says so (and vice versa)")
        if hosted and AuthMethod.NONE in self.auth_methods:
            raise ValueError("a hosted provider needs a credential")
        return self

    def to_spec(self) -> ProviderSpec:
        return ProviderSpec(
            id=self.id,
            display_name=self.display_name,
            kind=self.kind,
            default_base_url=self.default_base_url,
            base_url_mode=self.base_url_mode,
            auth_methods=tuple(self.auth_methods),
            capabilities=self.capabilities,
            docs_url=self.docs_url,
            official_base_urls=tuple(self.official_base_urls),
            official_base_url_patterns=tuple(self.official_base_url_patterns),
            subscription_note=self.subscription_note,
            notes=tuple(self.notes),
            group=self.group,
            key_url=self.key_url,
            data_notice=self.data_notice,
            data_source=self.data_source,
            plan_personal=self.personal_only,
            stream_usage=self.stream_usage,
            forwards=self.forwards,
            verified_sources=tuple(self.verified.source),
            verified_date=self.verified.date.isoformat(),
        )


class ProviderCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: Literal[1]
    providers: list[ProviderEntry] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def _unique_ids(self) -> ProviderCatalog:
        ids = [p.id for p in self.providers]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"duplicate provider ids: {', '.join(duplicates)}")
        return self


def parse_catalog(raw: object) -> ProviderCatalog:
    return ProviderCatalog.model_validate(raw)


@lru_cache
def load_catalog(path: Path = CATALOG_PATH) -> ProviderCatalog:
    """The validated catalog (raises on any bad entry: startup fails loudly)."""
    with open(path, encoding="utf-8") as f:
        return parse_catalog(yaml.safe_load(f))
