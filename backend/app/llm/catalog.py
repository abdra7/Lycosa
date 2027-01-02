"""Provider registry: one spec + adapter per supported provider.

The specs are data: `config/llm_providers.yml`, validated by
`app.llm.provider_catalog` when this module is imported (Sprint 17 Phase D,
ADR-051). Each entry names one of the adapters below and records where and
when its endpoint was checked in the provider's own documentation. A
capability is True only where the API documents it for the provider as a
whole; per-model support comes from model discovery. Model names are never
hard-coded here.
"""

from app.llm.adapters.anthropic import AnthropicAdapter
from app.llm.adapters.base import LLMAdapter
from app.llm.adapters.claude_subscription import ClaudeSubscriptionAdapter
from app.llm.adapters.gemini import GeminiAdapter
from app.llm.adapters.ollama import OllamaAdapter
from app.llm.adapters.openai_compat import (
    DeepSeekAdapter,
    GlmPlanAdapter,
    LMStudioAdapter,
    MistralAdapter,
    OpenAIAdapter,
    OpenAICompatibleAdapter,
    OpenCodeZenAdapter,
    OpenRouterAdapter,
    QwenAdapter,
    VLLMAdapter,
    XAIAdapter,
    ZaiAdapter,
)
from app.llm.adapters.responses import ChatGPTPlanAdapter
from app.llm.provider_catalog import ADAPTERS, load_catalog
from app.llm.spec import ProviderSpec

_ADAPTER_CLASSES: dict[str, type[LLMAdapter]] = {
    cls.__name__: cls
    for cls in (
        OpenAIAdapter,
        OpenAICompatibleAdapter,
        DeepSeekAdapter,
        QwenAdapter,
        XAIAdapter,
        GlmPlanAdapter,
        ZaiAdapter,
        MistralAdapter,
        OpenRouterAdapter,
        LMStudioAdapter,
        VLLMAdapter,
        OpenCodeZenAdapter,
        AnthropicAdapter,
        ClaudeSubscriptionAdapter,
        GeminiAdapter,
        OllamaAdapter,
        ChatGPTPlanAdapter,
    )
}
if set(_ADAPTER_CLASSES) != ADAPTERS:  # the schema's list and the code must agree
    raise RuntimeError("provider catalog adapter list is out of sync with the adapters")


def _build_registry() -> dict[str, LLMAdapter]:
    return {
        entry.id: _ADAPTER_CLASSES[entry.adapter](entry.to_spec())
        for entry in load_catalog().providers
    }


_REGISTRY: dict[str, LLMAdapter] = _build_registry()


def get(provider: str) -> LLMAdapter:
    """The adapter for a provider id; KeyError for unknown providers."""
    return _REGISTRY[provider]


def specs() -> list[ProviderSpec]:
    return [adapter.spec for adapter in _REGISTRY.values()]


def spec(provider: str) -> ProviderSpec:
    return _REGISTRY[provider].spec


def known(provider: str) -> bool:
    return provider in _REGISTRY
