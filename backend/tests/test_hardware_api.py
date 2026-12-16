"""Smart hardware detection on the controller (Sprint 17 Phase B): the v2
profile from registration, refresh through the agent, owner overrides and the
v1 fallback for older agents."""

import json
from pathlib import Path

import respx
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog, NodeHardwareOverride
from app.schemas.node import HardwareProfile
from tests.conftest import ADMIN_EMAIL, OPERATOR_EMAIL, bearer, login, make_node

FIXTURES = Path(__file__).parent / "fixtures" / "hw_v2"


def machine(name: str) -> dict:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


async def seed(db: AsyncSession, name: str, fixture: str, **kwargs):
    node = await make_node(db, name, **kwargs)
    node.hardware_profile = HardwareProfile.model_validate(machine(fixture)).model_dump(
        by_alias=True
    )
    await db.commit()
    await db.refresh(node)
    return node


async def test_register_stores_v2_and_keeps_v1_columns(
    client: AsyncClient, node_api_key, users: dict, db_session: AsyncSession
) -> None:
    raw_key, _ = node_api_key
    profile = machine("nvidia_igpu_windows")
    response = await client.post(
        "/api/v1/nodes/register",
        json={"name": "desk", "hardware_profile": profile},
        headers={"X-API-Key": raw_key},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["gpu_vram_gb"] == 12.0  # v1: largest dedicated card, unchanged
    assert body["hardware_profile"]["v2"]["schema"] == "hardware_profile.v2"
    token = await login(client, ADMIN_EMAIL)
    hw = (await client.get(f"/api/v1/nodes/{body['id']}/hardware", headers=bearer(token))).json()
    assert hw["schema_version"] == "v2"
    names = [d["name"] for d in hw["devices"]]
    assert names[:2] == ["NVIDIA GeForce RTX 4070", "Intel(R) UHD Graphics 770"]
    nvidia, intel = hw["devices"][:2]
    assert nvidia["memory_state"] == "detected"
    assert intel["memory_state"] == "estimated"  # shared memory, low confidence
    assert hw["ram_gb"] == 32.0 and hw["ram_state"] == "detected"


async def test_a_malformed_v2_never_breaks_registration(
    client: AsyncClient, node_api_key, db_session: AsyncSession
) -> None:
    raw_key, _ = node_api_key
    profile = machine("cpu_only_linux")
    profile["v2"]["gpus"] = [{"key": "", "memory_gb": -3}]
    response = await client.post(
        "/api/v1/nodes/register",
        json={"name": "odd", "hardware_profile": profile},
        headers={"X-API-Key": raw_key},
    )
    assert response.status_code == 201, response.text
    assert response.json()["hardware_profile"]["v2"] is None


async def test_older_agent_v1_profile_is_shown_with_lower_confidence(
    client: AsyncClient, users: dict, db_session: AsyncSession
) -> None:
    node = await make_node(db_session, "old-agent", ram_gb=16, gpu_vram_gb=8)
    node.hardware_profile = {
        "cpu_model": "i7",
        "cpu_cores": 8,
        "ram_gb": 16,
        "gpus": [{"model": "NVIDIA GeForce RTX 3070", "vram_gb": 8, "count": 1}],
        "storage_gb": 500,
        "os": {"name": "Windows"},
        "runtimes": [{"name": "ollama", "models": ["llama3.2:3b"]}],
    }
    await db_session.commit()
    token = await login(client, ADMIN_EMAIL)
    hw = (await client.get(f"/api/v1/nodes/{node.id}/hardware", headers=bearer(token))).json()
    assert hw["schema_version"] == "v1"
    (gpu,) = hw["devices"]
    assert gpu["backend"] == "cuda" and gpu["memory_gb"] == 8
    assert gpu["memory_state"] == "estimated"
    assert hw["runtime"]["ollama"]["models"] == ["llama3.2:3b"]
    assert any("older" in n for n in hw["notes"])


async def test_overrides_edit_memory_add_a_device_and_correct_ram(
    client: AsyncClient, users: dict, db_session: AsyncSession
) -> None:
    node = await seed(db_session, "custom-box", "unknown_gpu_linux")
    token = await login(client, OPERATOR_EMAIL)
    hw = (await client.get(f"/api/v1/nodes/{node.id}/hardware", headers=bearer(token))).json()
    (unknown,) = hw["devices"]
    assert unknown["memory_gb"] is None and unknown["memory_state"] == "unknown"

    response = await client.put(
        f"/api/v1/nodes/{node.id}/hardware/overrides",
        headers=bearer(token),
        json={
            "overrides": [
                {"device_key": unknown["key"], "memory_gb": 16, "note": "MTT S80"},
                {
                    "device_key": "user:egpu",
                    "added": True,
                    "memory_gb": 24,
                    "name": "RTX 3090 eGPU",
                    "vendor": "nvidia",
                    "backend": "cuda",
                },
            ],
            "ram_gb": 64,
        },
    )
    assert response.status_code == 200, response.text
    hw = response.json()
    by_key = {d["key"]: d for d in hw["devices"]}
    assert by_key[unknown["key"]]["memory_gb"] == 16
    assert by_key[unknown["key"]]["memory_state"] == "set_by_you"
    assert by_key[unknown["key"]]["detected_memory_gb"] is None
    assert by_key["user:egpu"]["added_by_you"] is True
    assert by_key["user:egpu"]["usable_by_ollama"] is True
    assert hw["ram_gb"] == 64 and hw["ram_state"] == "set_by_you"
    assert hw["detected_ram_gb"] == 32.0
    audit = (
        await db_session.execute(
            select(AuditLog).where(AuditLog.action == "node.hardware.override")
        )
    ).scalar_one()
    assert audit.detail["overrides"] == [unknown["key"], "user:egpu", "ram"]

    # PUT replaces the whole list
    response = await client.put(
        f"/api/v1/nodes/{node.id}/hardware/overrides", headers=bearer(token), json={}
    )
    assert response.status_code == 200
    assert response.json()["overrides"] == []
    assert response.json()["ram_state"] == "detected"


async def test_override_validation(client: AsyncClient, users: dict, db_session: AsyncSession):
    node = await seed(db_session, "val-box", "cpu_only_linux")
    token = await login(client, ADMIN_EMAIL)
    url = f"/api/v1/nodes/{node.id}/hardware/overrides"
    cases = [
        {"overrides": [{"device_key": "ram", "memory_gb": 8}]},
        {"overrides": [{"device_key": "x", "added": True}]},
        {"overrides": [{"device_key": "a", "memory_gb": 1}, {"device_key": "a", "memory_gb": 2}]},
        {"overrides": [{"device_key": "bad key!", "memory_gb": 1}]},
        {"overrides": [{"device_key": "a", "memory_gb": -1}]},
        {"overrides": [], "surprise": 1},
    ]
    for body in cases:
        response = await client.put(url, headers=bearer(token), json=body)
        assert response.status_code == 422, body
    rows = (await db_session.execute(select(NodeHardwareOverride))).scalars().all()
    assert rows == []


async def test_hardware_needs_an_operator(
    client: AsyncClient, node_api_key, db_session: AsyncSession
) -> None:
    node = await seed(db_session, "priv-box", "cpu_only_linux")
    raw_key, _ = node_api_key
    response = await client.get(f"/api/v1/nodes/{node.id}/hardware", headers={"X-API-Key": raw_key})
    assert response.status_code == 403


@respx.mock(assert_all_mocked=False)
async def test_refresh_asks_the_agent_and_stores_the_new_profile(
    respx_mock, client: AsyncClient, users: dict, db_session: AsyncSession
) -> None:
    node = await seed(db_session, "fresh-box", "cpu_only_linux")
    route = respx_mock.get("http://fresh-box:8010/hardware").mock(
        return_value=Response(200, json=machine("two_vendors_linux"))
    )
    token = await login(client, ADMIN_EMAIL)
    response = await client.post(f"/api/v1/nodes/{node.id}/hardware/refresh", headers=bearer(token))
    assert response.status_code == 200, response.text
    assert route.calls.last.request.url.params["refresh"] == "true"
    assert route.calls.last.request.headers["X-Agent-Token"] == node.agent_token
    vendors = [d["vendor"] for d in response.json()["devices"]]
    assert vendors == ["nvidia", "amd"]
    await db_session.refresh(node)
    assert node.gpu_vram_gb == 24.0
    audit = (
        await db_session.execute(select(AuditLog).where(AuditLog.action == "node.hardware.refresh"))
    ).scalar_one()
    assert audit.detail == {"devices": 2}


@respx.mock(assert_all_mocked=False)
async def test_refresh_errors(respx_mock, client: AsyncClient, users: dict, db_session):
    token = await login(client, ADMIN_EMAIL)
    old = await seed(db_session, "old-box", "cpu_only_linux")
    respx_mock.get("http://old-box:8010/hardware").mock(return_value=Response(404))
    response = await client.post(f"/api/v1/nodes/{old.id}/hardware/refresh", headers=bearer(token))
    assert response.status_code == 409 and "too old" in response.json()["error"]["message"]

    bad = await seed(db_session, "bad-box", "cpu_only_linux")
    respx_mock.get("http://bad-box:8010/hardware").mock(
        return_value=Response(200, json={"cpu_model": ""})
    )
    response = await client.post(f"/api/v1/nodes/{bad.id}/hardware/refresh", headers=bearer(token))
    assert response.status_code == 502

    big = await seed(db_session, "big-box", "cpu_only_linux")
    respx_mock.get("http://big-box:8010/hardware").mock(
        return_value=Response(200, content=b"[" + b"0," * 400_000 + b"0]")
    )
    response = await client.post(f"/api/v1/nodes/{big.id}/hardware/refresh", headers=bearer(token))
    assert response.status_code == 502

    sleepy = await seed(db_session, "sleepy-box", "cpu_only_linux", status="offline")
    response = await client.post(
        f"/api/v1/nodes/{sleepy.id}/hardware/refresh", headers=bearer(token)
    )
    assert response.status_code == 409


async def test_deleting_a_node_removes_its_overrides(
    client: AsyncClient, users: dict, db_session: AsyncSession
) -> None:
    node = await seed(db_session, "gone-box", "cpu_only_linux")
    token = await login(client, ADMIN_EMAIL)
    await client.put(
        f"/api/v1/nodes/{node.id}/hardware/overrides", headers=bearer(token), json={"ram_gb": 8}
    )
    response = await client.delete(f"/api/v1/nodes/{node.id}", headers=bearer(token))
    assert response.status_code == 204
    rows = (await db_session.execute(select(NodeHardwareOverride))).scalars().all()
    assert rows == []
