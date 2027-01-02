"""Sprint 17 Phase D: the provider catalog as data (config/llm_providers.yml).

- the 17 specs that were Python literals come out identical (snapshot);
- the YAML schema rejects unsafe or incomplete entries;
- every spec builds its adapter, every page is on the desktop allowlist;
- each OpenAI-compatible provider lists models and chats through a recorded
  fixture (respx; no provider is contacted);
- plan endpoints and regional choices accept only the documented URLs.
"""

import copy
import dataclasses
import importlib.util
import json
import re
from pathlib import Path
from urllib.parse import urlsplit

import httpx
import pytest
import respx
import yaml
from pydantic import ValidationError

from app.llm import catalog
from app.llm.accounts import resolve_base_url
from app.llm.adapters.openai_compat import (
    GlmPlanAdapter,
    OpenAICompatibleAdapter,
    ZaiAdapter,
)
from app.llm.errors import EndpointNotAllowedError
from app.llm.http import Connection
from app.llm.netpolicy import PUBLIC_ONLY, local_policy, parse_networks
from app.llm.provider_catalog import CATALOG_PATH, load_catalog, parse_catalog
from app.llm.spec import BaseUrlMode, ProviderGroup, ProviderKind
from app.llm.types import LLMRequest, Message

SNAPSHOT = Path(__file__).parent / "fixtures" / "provider_specs_v1_snapshot.json"
LINKS_RS = Path(__file__).parents[2] / "desktop-tauri" / "src-tauri" / "src" / "links.rs"
AGENT_SERVERS = Path(__file__).parents[2] / "agent" / "lycosa_agent" / "runtimes" / "servers.json"
LAN = local_policy(parse_networks("127.0.0.0/8"))
KEY = "sk-test-not-real"

# the Sprint 17 §9.2 T1 / T1-local providers this phase adds
T1 = {
    "fireworks", "novita", "vercel_ai_gateway", "zai", "zai_coding", "moonshot", "arcee",
    "gmi_cloud", "nebius", "minimax_cn", "alibaba_coding_plan", "alibaba_token_plan",
    "kilo_code", "xiaomi_mimo", "tencent_tokenhub", "commandcode", "huggingface", "nvidia",
    "ollama_cloud", "stepfun", "meta", "deepinfra", "together", "groq", "cerebras",
}  # fmt: skip
T1_LOCAL = {"sglang", "llamacpp", "litellm", "localai", "jan", "clawrouter"}


def raw_catalog() -> dict:
    with open(CATALOG_PATH, encoding="utf-8") as f:
        return yaml.safe_load(f)


def entry(provider: str) -> dict:
    return copy.deepcopy(next(p for p in raw_catalog()["providers"] if p["id"] == provider))


def with_entry(e: dict) -> dict:
    return {"version": 1, "providers": [e]}


# --- migration: the literals came out identical ------------------------------


def test_the_seventeen_original_specs_are_unchanged():
    snapshot = json.loads(SNAPSHOT.read_text())
    assert len(snapshot) == 17
    for expected in snapshot:
        adapter = catalog.get(expected["id"])
        spec = adapter.spec
        got = dataclasses.asdict(spec)
        got["kind"] = spec.kind.value
        got["base_url_mode"] = spec.base_url_mode.value
        got["auth_methods"] = [m.value for m in spec.auth_methods]
        # these came later (ADR-095, ADR-099)
        later = {"live", "hears", "reads_aloud"}
        got["capabilities"] = spec.capabilities.model_dump(mode="json", exclude=later)
        for key in ("official_base_urls", "official_base_url_patterns", "notes"):
            got[key] = list(getattr(spec, key))
        got["adapter"] = type(adapter).__name__
        for key, value in expected.items():
            assert got[key] == value, (expected["id"], key)


def test_catalog_lists_the_new_providers_and_nothing_vanished():
    ids = {s.id for s in catalog.specs()}
    snapshot_ids = {s["id"] for s in json.loads(SNAPSHOT.read_text())}
    assert snapshot_ids <= ids
    assert T1 <= ids and T1_LOCAL <= ids
    assert len(ids) == len(catalog.specs())


# --- every spec ------------------------------------------------------------------


def test_every_spec_builds_its_adapter_and_records_its_check():
    for spec in catalog.specs():
        adapter = catalog.get(spec.id)
        assert adapter.provider == spec.id
        assert spec.verified_sources and spec.verified_date
        assert spec.capabilities.chat is True
        assert spec.capabilities.embeddings is False


def test_new_providers_use_the_compatible_adapter_and_leave_capabilities_unknown():
    for provider in T1 | T1_LOCAL:
        spec = catalog.spec(provider)
        # Z.ai differs in how much a model thinks (test_effort.py), its plan in its faults too
        own = {"zai": ZaiAdapter, "zai_coding": GlmPlanAdapter}.get(
            provider, OpenAICompatibleAdapter
        )
        assert type(catalog.get(provider)) is own
        # the plan was read again when its page got its own words (test_glm_plan.py)
        assert spec.verified_date == ("2027-01-01" if provider == "zai_coding" else "2026-12-20")
        caps = spec.capabilities.model_dump()
        # only chat is claimed: streaming, tools and the rest stay unknown
        assert {k for k, v in caps.items() if v is True} == {"chat"}


def test_hosted_providers_are_https_and_never_take_a_user_url():
    for spec in catalog.specs():
        if spec.kind in (ProviderKind.CLOUD, ProviderKind.AGGREGATOR):
            assert spec.base_url_mode != BaseUrlMode.USER, spec.id
            assert spec.default_base_url.startswith("https://"), spec.id
            assert spec.credential_required, spec.id


def test_local_runtimes_default_to_this_computer_and_need_no_key():
    for provider in T1_LOCAL:
        spec = catalog.spec(provider)
        assert spec.kind == ProviderKind.LOCAL and spec.group == ProviderGroup.NETWORK
        assert urlsplit(spec.default_base_url).hostname == "localhost"
        assert not spec.credential_required and spec.allow_http


def test_the_agent_ships_the_same_list_of_local_programs():
    """The agent is installed without the controller, so it has a copy."""
    if not AGENT_SERVERS.is_file():
        pytest.skip("not in the repository")
    specs = [s for s in catalog.specs() if s.kind == ProviderKind.LOCAL]
    assert json.loads(AGENT_SERVERS.read_text(encoding="utf-8")) == [
        {"id": s.id, "name": s.display_name, "url": s.default_base_url, "docs_url": s.docs_url}
        for s in specs
    ]


def test_groups_follow_the_provider_kind():
    for spec in catalog.specs():
        if spec.kind in (ProviderKind.LOCAL, ProviderKind.COMPATIBLE):
            assert spec.group == ProviderGroup.NETWORK
        else:
            assert spec.group != ProviderGroup.NETWORK
    plans = {s.id for s in catalog.specs() if s.group == ProviderGroup.PLANS}
    assert {"chatgpt", "claude_subscription", "opencode_go", "zai_coding"} <= plans
    assert {"alibaba_coding_plan", "alibaba_token_plan", "commandcode"} <= plans


def test_every_page_is_on_the_desktop_allowlist():
    source = LINKS_RS.read_text()
    block = source.split("pub const PROVIDER_PAGES", 1)[1].split("];", 1)[0]
    allowed: dict[str, list[str]] = {}
    for host, prefixes in re.findall(r'\(\s*"([^"]+)",\s*&\[([^\]]*)\],?\s*\)', block):
        allowed[host] = re.findall(r'"([^"]+)"', prefixes)
    assert allowed, "PROVIDER_PAGES not found in links.rs"
    for spec in catalog.specs():
        for url in (spec.docs_url, spec.key_url, spec.data_source):
            if url is None:
                continue
            parts = urlsplit(url)
            assert parts.hostname in allowed, (spec.id, url)
            path = parts.path or "/"  # the url crate reads an empty path as "/"
            assert any(path.startswith(p) for p in allowed[parts.hostname]), (spec.id, url)


def test_free_tiers_that_may_train_say_so():
    for provider in ("gemini", "openrouter", "opencode_zen"):
        spec = catalog.spec(provider)
        assert spec.data_notice and spec.data_source
        assert "train" in spec.data_notice or "improve" in spec.data_notice


# --- regional choices and plan endpoints -------------------------------------------


@pytest.mark.parametrize(
    ("provider", "url"),
    [
        ("zai", "https://open.bigmodel.cn/api/paas/v4"),
        ("moonshot", "https://api.moonshot.cn/v1"),
        ("stepfun", "https://api.stepfun.com/v1"),
        ("tencent_tokenhub", "https://tokenhub.tencentcloudmaas.com/v1"),
        ("alibaba_coding_plan", "https://coding.dashscope.aliyuncs.com/v1"),
        (
            "alibaba_token_plan",
            "https://token-plan.cn-beijing.maas.aliyuncs.com/compatible-mode/v1",
        ),
        ("kilo_code", "https://api.kilo.ai/api/gateway"),
    ],
)
def test_documented_regional_endpoints_are_accepted(provider, url):
    spec = catalog.spec(provider)
    assert resolve_base_url(spec, None) == spec.default_base_url
    assert resolve_base_url(spec, url) == url


@pytest.mark.parametrize(
    ("provider", "url"),
    [
        ("zai", "https://api.z.ai.evil.example/api/paas/v4"),
        ("moonshot", "https://api.moonshot.cn.attacker.io/v1"),
        ("alibaba_coding_plan", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1"),
        ("alibaba_token_plan", "https://token-plan.us-east-1.maas.aliyuncs.com/compatible-mode/v1"),
        ("stepfun", "http://api.stepfun.ai/v1"),
        ("groq", "https://example.com/openai/v1"),
        ("cerebras", "https://api.cerebras.ai/v2"),
    ],
)
def test_lookalike_or_other_endpoints_are_refused(provider, url):
    with pytest.raises(EndpointNotAllowedError):
        resolve_base_url(catalog.spec(provider), url)


def test_coding_and_token_plans_are_personal_by_the_providers_terms():
    for provider in ("alibaba_coding_plan", "alibaba_token_plan"):
        spec = catalog.spec(provider)
        assert spec.personal_only and spec.plan_personal
        assert any("interactive" in n for n in spec.notes)
    assert not catalog.spec("groq").personal_only


# --- schema: unsafe or incomplete entries are refused ------------------------------


def test_the_shipped_catalog_validates():
    load_catalog.cache_clear()
    assert len(load_catalog().providers) == len(catalog.specs())


@pytest.mark.parametrize(
    ("provider", "change", "message"),
    [
        ("groq", {"default_base_url": "http://api.groq.com/openai/v1"}, "HTTPS"),
        ("groq", {"base_url_mode": "user"}, "fixed or an official choice"),
        ("groq", {"adapter": "os.system"}, "unknown adapter"),
        ("groq", {"id": "Groq!"}, "pattern"),
        ("groq", {"docs_url": "http://console.groq.com/docs"}, "https"),
        ("groq", {"key_url": "https://user:pw@console.groq.com/keys"}, "https"),
        ("groq", {"auth_methods": ["none"]}, "credential"),
        ("groq", {"group": "network"}, "network group"),
        ("groq", {"default_base_url": "https://api.groq.com/openai/v1/"}, "must not end"),
        ("groq", {"data_notice": "may train"}, "data notice"),
        ("groq", {"verified": {"source": [], "date": "2026-12-20"}}, "at least 1"),
        ("groq", {"verified": {"source": "https://x.example", "date": "soon"}}, "date"),
        ("groq", {"personal_only": True}, "plans"),
        ("groq", {"surprise": 1}, "Extra inputs"),
        ("zai", {"default_base_url": "https://api.z.ai/api/other/v4"}, "none of the official"),
        ("zai", {"official_base_urls": ["https://evil.example/v4"]}, "matches no pattern"),
        ("zai", {"official_base_url_patterns": [r".*"]}, "https://"),
        ("sglang", {"default_base_url": "http://10.0.0.5:30000/v1"}, "loopback"),
        ("sglang", {"group": "cloud"}, "network group"),
    ],
)
def test_bad_entries_are_refused(provider, change, message):
    e = entry(provider)
    e.update(change)
    with pytest.raises(ValidationError, match=message):
        parse_catalog(with_entry(e))


def test_duplicate_ids_and_unknown_versions_are_refused():
    e = entry("groq")
    with pytest.raises(ValidationError, match="duplicate"):
        parse_catalog({"version": 1, "providers": [e, copy.deepcopy(e)]})
    with pytest.raises(ValidationError):
        parse_catalog({"version": 2, "providers": [e]})


def test_unknown_capability_stays_unknown_not_false():
    e = entry("groq")
    spec = parse_catalog(with_entry(e)).providers[0].to_spec()
    assert spec.capabilities.tool_calling is None
    assert spec.capabilities.streaming is None


# --- a recorded fixture per OpenAI-compatible provider --------------------------------


def _conn(provider: str) -> Connection:
    spec = catalog.spec(provider)
    return Connection(
        provider=provider,
        base_url=spec.default_base_url,
        credential=KEY,
        policy=LAN if spec.allow_http else PUBLIC_ONLY,
    )


@pytest.mark.parametrize("provider", sorted(T1 | T1_LOCAL))
@respx.mock
async def test_each_new_provider_lists_models_and_chats(provider):
    spec = catalog.spec(provider)
    base = spec.default_base_url
    models = respx.get(f"{base}/models").mock(
        return_value=httpx.Response(
            200, json={"object": "list", "data": [{"id": f"{provider}/m-1", "object": "model"}]}
        )
    )
    chat = respx.post(f"{base}/chat/completions").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": "c-1",
                "model": f"{provider}/m-1",
                "choices": [
                    {
                        "index": 0,
                        "message": {"role": "assistant", "content": "pong"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1, "total_tokens": 4},
            },
        )
    )
    adapter = catalog.get(provider)
    listed = await adapter.list_models(_conn(provider))
    assert [m.id for m in listed] == [f"{provider}/m-1"]
    response = await adapter.generate(
        _conn(provider),
        LLMRequest(model=f"{provider}/m-1", messages=[Message(role="user", content="ping")]),
    )
    assert response.content == "pong" and response.usage.total_tokens == 4
    # the key goes to this provider's own host only, as a bearer token
    for route in (models, chat):
        request = route.calls.last.request
        assert request.url.host == urlsplit(base).hostname
        assert request.headers["authorization"] == f"Bearer {KEY}"
    body = json.loads(chat.calls.last.request.content)
    assert body["model"] == f"{provider}/m-1" and body["stream"] is False
    assert "stream_options" not in body  # not documented for these providers yet


@pytest.mark.parametrize("provider", sorted(T1))
@respx.mock
async def test_each_hosted_provider_maps_a_bad_key_to_an_auth_error(provider):
    from app.llm.errors import AuthenticationError

    base = catalog.spec(provider).default_base_url
    respx.get(f"{base}/models").mock(
        return_value=httpx.Response(401, json={"error": {"message": "invalid api key"}})
    )
    with pytest.raises(AuthenticationError):
        await catalog.get(provider).list_models(_conn(provider))


def test_the_public_list_of_providers_is_the_catalog():
    """docs/SUPPORTED_MODELS.md: run scripts/provider_matrix.py after a change."""
    path = Path(__file__).parents[1] / "scripts" / "provider_matrix.py"
    spec = importlib.util.spec_from_file_location("provider_matrix", path)
    matrix = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(matrix)
    text = matrix.PAGE.read_text(encoding="utf-8")
    assert matrix.page(text) == text
    assert text.count("\n| ") - 3 == len(catalog.specs())
