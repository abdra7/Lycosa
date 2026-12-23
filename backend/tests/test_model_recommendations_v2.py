"""Best models for this computer (Sprint 17 Phase C): catalog schema and links,
ranking on every recorded machine, the v2 endpoint, and the v1 response kept."""

import json
from pathlib import Path

import pytest
import respx
from httpx import AsyncClient, Response
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.model_catalog import Catalog, CatalogModel
from app.schemas.node import HardwareProfile
from app.services.llm_recommendation import load_catalog_v2, recommend_v2
from app.services.official_links import OFFICIAL_DOWNLOAD_HOSTS
from tests.conftest import ADMIN_EMAIL, bearer, login, make_node
from tests.test_model_fit import hardware

FIXTURES = Path(__file__).parent / "fixtures" / "hw_v2"
MACHINES = sorted(p.stem for p in FIXTURES.glob("*.json"))


def test_catalog_v2_is_valid_and_broad() -> None:
    catalog = load_catalog_v2()
    assert 28 <= len(catalog.models) <= 40
    sizes = [m.params_b for m in catalog.models]
    assert min(sizes) <= 1.5 and max(sizes) >= 70
    for case in ("chat", "coding", "vision", "reasoning"):
        assert sum(case in m.use_cases for m in catalog.models) >= 4, case
    for m in catalog.models:
        assert m.verified.sources and m.verified.checked
        assert m.architecture.layers >= sum(g.layers for g in m.architecture.attention)


def test_every_link_is_official() -> None:
    for machine in ("cpu_only_linux", "two_vendors_linux"):
        result = recommend_v2(hardware(machine))
        for rec in result.models:
            for url in (rec.links.ollama, rec.links.huggingface, rec.links.huggingface_download):
                if url is None:
                    continue
                assert url.startswith("https://")
                assert url.split("/")[2] in OFFICIAL_DOWNLOAD_HOSTS
            assert rec.links.ollama.startswith("https://ollama.com/library/")
            if rec.links.huggingface:
                assert "/blob/" in rec.links.huggingface
                assert rec.links.huggingface_download.endswith("?download=true")


def _entry(**overrides) -> dict:
    data = load_catalog_v2().models[0].model_dump()
    data.update(overrides)
    return data


@pytest.mark.parametrize(
    "bad",
    [
        {"quants": [{"quant": "q4_K_M", "tag": "https://evil.example/x", "size_gb": 1}]},
        {"huggingface": {"repo": "a/b", "revision": "main", "file": "x.gguf"}},
        {"huggingface": {"repo": "a/b", "revision": "0" * 40, "file": "../x.gguf"}},
        {"verified": {"sources": ["https://evil.example/"], "checked": "2026-12-16"}},
        {"active_params_b": 999},
        {"surprise": True},
    ],
)
def test_catalog_schema_rejects_bad_entries(bad: dict) -> None:
    with pytest.raises(ValidationError):
        CatalogModel.model_validate(_entry(**bad))


def test_catalog_rejects_duplicate_ids() -> None:
    first = load_catalog_v2().models[0].model_dump()
    with pytest.raises(ValidationError):
        Catalog.model_validate(
            {"schema": 2, "checked": "2026-12-16", "methodology": "x", "models": [first, first]}
        )


@pytest.mark.parametrize("machine", MACHINES)
def test_ranking_on_every_recorded_machine(machine: str) -> None:
    result = recommend_v2(hardware(machine))
    assert result.models, machine
    assert "chat" in result.top_picks, machine  # every machine can run something
    picks = {r.id: r for r in result.models if r.top_pick_for}
    for case, model_id in result.top_picks.items():
        rec = picks[model_id]
        assert rec.verdict != "no" and case in rec.use_cases
    # top picks first, then runnable before not runnable
    order = [r.verdict for r in result.models if not r.top_pick_for]
    ranks = {"gpu": 0, "partial": 1, "cpu": 2, "no": 3}
    assert [ranks[v] for v in order] == sorted(ranks[v] for v in order)
    for rec in result.models:
        assert rec.memory_low_gb <= rec.memory_high_gb
        assert rec.why


def test_expected_picks_on_representative_machines() -> None:
    gpu24 = recommend_v2(hardware("two_vendors_linux"))
    assert gpu24.machine.gpu_backend == "cuda" and gpu24.machine.gpu_devices == [
        "NVIDIA GeForce RTX 3090"
    ]
    assert gpu24.top_picks["coding"] == "qwen3.6-27b"
    rtx4070 = recommend_v2(hardware("nvidia_igpu_windows"))
    for pick in rtx4070.top_picks.values():
        rec = next(r for r in rtx4070.models if r.id == pick)
        assert rec.verdict == "gpu"  # a full GPU fit wins over a bigger partial offload
    small = recommend_v2(hardware("container_cgroup_v1"))  # 4 GB
    assert small.top_picks == {"chat": "llama3.2-1b"}
    pi = recommend_v2(hardware("raspberry_pi5"))
    assert all(r.speed in ("usable", "slow") for r in pi.models if r.verdict != "no")


def test_filters_context_and_installed() -> None:
    hw = hardware("nvidia_igpu_windows")
    coding = recommend_v2(hw, use_case="coding")
    assert coding.models and all("coding" in r.use_cases for r in coding.models)
    long = recommend_v2(hw, context=32768)
    short = recommend_v2(hw, context=4096)
    kv = {r.id: r.kv_cache_gb for r in short.models}
    assert all(r.kv_cache_gb >= kv[r.id] for r in long.models)
    installed = {r.id for r in short.models if r.installed}
    assert installed == {"llama3.2-3b"}  # the fixture's Ollama has llama3.2:3b
    assert short.ollama_installed is True and short.runtime_downloads == {}


def test_missing_ollama_offers_official_runtime_downloads() -> None:
    result = recommend_v2(hardware("cpu_only_linux"))
    assert result.ollama_installed is False
    assert result.runtime_downloads["ollama"] == "https://ollama.com/download"


async def _seed(db: AsyncSession, name: str, fixture: str):
    node = await make_node(db, name, models=[])
    node.hardware_profile = HardwareProfile.model_validate(
        json.loads((FIXTURES / f"{fixture}.json").read_text(encoding="utf-8"))
    ).model_dump(by_alias=True)
    await db.commit()
    await db.refresh(node)
    return node


async def test_recommendations_endpoint(
    client: AsyncClient, users: dict, db_session: AsyncSession
) -> None:
    node = await _seed(db_session, "rec-box", "nvidia_igpu_windows")
    token = await login(client, ADMIN_EMAIL)
    url = f"/api/v1/nodes/{node.id}/recommendations"
    response = await client.get(url, headers=bearer(token))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["context"] == 4096 and body["machine"]["gpu_backend"] == "cuda"
    assert body["top_picks"]["chat"]
    response = await client.get(
        url, params={"use_case": "vision", "context": 8192}, headers=bearer(token)
    )
    assert response.status_code == 200
    assert all(m["vision"] for m in response.json()["models"])
    for params in ({"use_case": "poetry"}, {"context": 5000}):
        assert (await client.get(url, params=params, headers=bearer(token))).status_code == 422
    # the v1 endpoint is unchanged
    v1 = await client.get(f"/api/v1/nodes/{node.id}/llm-recommendations", headers=bearer(token))
    assert v1.status_code == 200
    assert set(v1.json()[0]) == {
        "model",
        "params_b",
        "use_case",
        "runnable",
        "runs_on",
        "recommended",
        "installed",
        "reason",
        "download_url",
    }


async def test_overrides_change_recommendations(
    client: AsyncClient, users: dict, db_session: AsyncSession
) -> None:
    node = await _seed(db_session, "ovr-box", "cpu_only_linux")
    token = await login(client, ADMIN_EMAIL)
    url = f"/api/v1/nodes/{node.id}/recommendations"
    before = (await client.get(url, headers=bearer(token))).json()
    assert before["machine"]["gpu_backend"] is None
    await client.put(
        f"/api/v1/nodes/{node.id}/hardware/overrides",
        headers=bearer(token),
        json={
            "overrides": [
                {
                    "device_key": "user:gpu",
                    "added": True,
                    "memory_gb": 24,
                    "vendor": "nvidia",
                    "backend": "cuda",
                    "name": "RTX 3090 (eGPU)",
                }
            ]
        },
    )
    after = (await client.get(url, headers=bearer(token))).json()
    assert after["machine"]["gpu_devices"] == ["RTX 3090 (eGPU)"]
    assert after["machine"]["uses_your_settings"] is True
    assert all(m["uses_your_settings"] for m in after["models"])


@respx.mock(assert_all_mocked=False)
async def test_rescan_marks_the_model_installed(
    respx_mock, client: AsyncClient, users: dict, db_session: AsyncSession
) -> None:
    node = await _seed(db_session, "scan2-box", "nvidia_igpu_windows")
    respx_mock.get("http://scan2-box:8010/runtimes").mock(
        return_value=Response(404)
    )  # an older agent
    respx_mock.get("http://scan2-box:8010/models").mock(
        return_value=Response(200, json=["gemma4:12b"])
    )
    token = await login(client, ADMIN_EMAIL)
    await client.post(f"/api/v1/nodes/{node.id}/models/rescan", headers=bearer(token))
    body = (
        await client.get(f"/api/v1/nodes/{node.id}/recommendations", headers=bearer(token))
    ).json()
    installed = {m["id"] for m in body["models"] if m["installed"]}
    assert installed == {"gemma4-12b"}  # the default tag counts for its q4 build
