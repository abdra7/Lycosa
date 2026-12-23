"""The models a computer has: which one runs, and why a chosen one can't."""

import json
import uuid
from datetime import UTC, datetime

import pytest
import respx
from httpx import AsyncClient, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import API_KEY_HEADER
from app.models import AuditLog
from app.services import node_models
from tests.conftest import ADMIN_EMAIL, bearer, login, make_node

OK = Response(200, json={"status": "succeeded", "output": "ok"})
# a 12 GB card with a large model still loaded from the last question
LOADED = {
    "runtime_health": {"ollama": True},
    "ram_available_mb": 9000,
    "gpus": [{"index": 0, "memory_total_mb": 12288, "memory_used_mb": 10800}],
}


def details(name: str, *capabilities: str, **more) -> dict:
    return {"name": name, "capabilities": list(capabilities) or None, **more}


async def with_models(db: AsyncSession, name: str, *models: dict, **kwargs):
    node = await make_node(db, name, role=kwargs.pop("role", "hybrid"), **kwargs)
    node.hardware_profile = {
        "runtimes": [
            {"name": "ollama", "models": [m["name"] for m in models], "details": list(models)}
        ]
    }
    await db.commit()
    return node


async def ask(client: AsyncClient, **body) -> dict:
    token = await login(client, ADMIN_EMAIL)
    response = await client.post(
        "/api/v1/tasks", json={"prompt": "hello", **body}, headers=bearer(token)
    )
    assert response.status_code == 201, response.text
    return response.json()


# --- a chosen computer and model ---------------------------------------------


@respx.mock(assert_all_mocked=False)
async def test_a_loaded_model_does_not_block_the_one_the_user_chose(
    respx_mock, client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await make_node(
        db_session,
        "chosen",
        role="hybrid",
        gpu_vram_gb=12,
        metrics=LOADED,
        models=["big-model:14b", "llama3.2:1b"],
    )
    target = respx_mock.post("http://chosen:8010/execute").mock(return_value=OK)
    task = await ask(client, node_id=str(node.id), model="llama3.2:1b")
    assert task["status"] == "succeeded", task["error"]
    assert json.loads(target.calls.last.request.content)["model"] == "llama3.2:1b"
    # the user sees which computer answered
    assert task["result"]["node_name"] == "chosen"


@respx.mock(assert_all_mocked=False)
async def test_a_loaded_model_does_not_block_auto_select(
    respx_mock, client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    await make_node(
        db_session, "only", role="hybrid", metrics=LOADED, models=["big-model:14b", "llama3.2:1b"]
    )
    respx_mock.post("http://only:8010/execute").mock(return_value=OK)
    assert (await ask(client, model="llama3.2:1b"))["status"] == "succeeded"


@respx.mock(assert_all_mocked=False)
async def test_auto_select_prefers_the_computer_with_free_memory(
    respx_mock, client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    free = {"gpus": [{"index": 0, "memory_total_mb": 12288, "memory_used_mb": 500}]}
    await make_node(db_session, "full", role="hybrid", metrics=LOADED, models=["llama3.2:1b"])
    await make_node(db_session, "roomy", role="hybrid", metrics=free, models=["llama3.2:1b"])
    respx_mock.post("http://roomy:8010/execute").mock(return_value=OK)
    task = await ask(client, model="llama3.2:1b")
    assert task["result"]["node_name"] == "roomy"


async def test_the_users_own_memory_limit_still_refuses(
    client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await make_node(db_session, "chosen", role="hybrid", metrics=LOADED)
    node.last_heartbeat_at = datetime.now(UTC)
    await db_session.commit()
    task = await ask(client, node_id=str(node.id), required_vram_mb=6000)
    assert task["status"] == "failed"
    assert "6000 MB" in task["error"]


@pytest.mark.parametrize(
    ("case", "expected"),
    [
        ("typo", ["doesn't have the model llama3.2-1b", "llama3.2:1b", "Rescan models"]),
        ("embedding", ["nomic-embed-text can't answer prompts"]),
        ("no_models", ["has no local model"]),
        ("runtime_down", ["Ollama isn't answering"]),
        ("role", ["role is storage", "general"]),
    ],
)
async def test_a_refused_choice_says_why(
    case: str, expected: list[str], client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await with_models(
        db_session,
        "chosen",
        *(
            []
            if case == "no_models"
            else [
                details("nomic-embed-text", "embedding"),
                details("llama3.2:1b", "completion", "tools"),
            ]
        ),
        role="storage" if case == "role" else "hybrid",
        metrics={"runtime_health": {"ollama": case != "runtime_down"}},
    )
    model = {"typo": "llama3.2-1b", "embedding": "nomic-embed-text"}.get(case)
    task = await ask(client, node_id=str(node.id), model=model)
    assert task["status"] == "failed"
    assert "Selected node can't run this: chosen" in task["error"]
    assert "No other node was used" in task["error"]
    for text in expected:
        assert text in task["error"]
    assert str(node.id) not in task["error"]


# --- which model runs when none is named ----------------------------------------


async def test_blank_means_the_first_model_that_can_chat(db_session: AsyncSession) -> None:
    node = await with_models(
        db_session,
        "n",
        details("nomic-embed-text", "embedding"),
        details("cloud:120b", "completion", remote=True),
        details("mystery:7b"),
        details("llama3.2:1b", "completion"),
    )
    assert node_models.model_for(node).name == "llama3.2:1b"
    node.default_model = {"runtime": "ollama", "name": "mystery:7b"}
    assert node_models.model_for(node).name == "mystery:7b"
    node.default_model = {"runtime": "ollama", "name": "removed:7b"}
    assert node_models.model_for(node).name == "llama3.2:1b"


async def test_never_an_embedding_model_nor_one_that_runs_elsewhere(
    db_session: AsyncSession,
) -> None:
    node = await with_models(
        db_session,
        "n",
        details("nomic-embed-text", "embedding"),
        details("cloud:120b", "completion", remote=True),
    )
    assert node_models.model_for(node) is None


async def test_an_older_agent_reports_only_names(db_session: AsyncSession) -> None:
    node = await make_node(db_session, "old", models=["a:1b", "b:2b"])
    assert node_models.model_for(node).name == "a:1b"
    assert [m.can_chat for m in node_models.installed(node)] == [None, None]


async def test_privacy_refuses_a_model_that_leaves_the_computer(
    client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await with_models(
        db_session, "chosen", details("cloud:120b", "completion", remote=True), metrics={}
    )
    task = await ask(client, node_id=str(node.id), model="cloud:120b", requires_privacy=True)
    assert task["status"] == "failed"
    assert "leave" in task["error"]


@respx.mock(assert_all_mocked=False)
async def test_the_default_model_runs_when_none_is_named(
    respx_mock, client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await with_models(
        db_session,
        "chosen",
        details("big:14b", "completion"),
        details("small:1b", "completion"),
    )
    headers = bearer(await login(client, ADMIN_EMAIL))
    url = f"/api/v1/nodes/{node.id}"
    choice = {"runtime": "ollama", "name": "small:1b"}
    saved = await client.patch(url, json={"default_model": choice}, headers=headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["default_model"] == choice
    target = respx_mock.post("http://chosen:8010/execute").mock(return_value=OK)
    task = await ask(client, node_id=str(node.id))
    assert json.loads(target.calls.last.request.content)["model"] == "small:1b"
    assert task["result"]["model"] == "small:1b"

    # other changes keep it, null clears it
    assert (await client.patch(url, json={"name": "renamed"}, headers=headers)).json()[
        "default_model"
    ] == choice
    cleared = await client.patch(url, json={"default_model": None}, headers=headers)
    assert cleared.json()["default_model"] is None
    changes = (
        (await db_session.execute(select(AuditLog).where(AuditLog.action == "node.update")))
        .scalars()
        .all()
    )
    assert {"default_model": "ollama/small:1b"} in [c.detail for c in changes]


@pytest.mark.parametrize("name", ["missing:1b", "nomic-embed-text"])
async def test_a_default_must_be_installed_and_able_to_chat(
    name: str, client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await with_models(db_session, "n", details("nomic-embed-text", "embedding"))
    response = await client.patch(
        f"/api/v1/nodes/{node.id}",
        json={"default_model": {"runtime": "ollama", "name": name}},
        headers=bearer(await login(client, ADMIN_EMAIL)),
    )
    assert response.status_code == 422, response.text
    assert name in response.text


# --- the list -----------------------------------------------------------------


async def test_the_list_says_what_each_model_can_do(
    client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await with_models(
        db_session,
        "n",
        details("nomic-embed-text", "embedding"),
        details(
            "qwen:8b",
            "completion",
            "tools",
            "vision",
            "thinking",
            size_bytes=5 * 10**9,
            context_length=40960,
            parameters="8.2B",
            quantization="Q4_K_M",
        ),
        details("mystery:7b"),
    )
    node.default_model = {"runtime": "ollama", "name": "gone:1b"}
    await db_session.commit()
    headers = bearer(await login(client, ADMIN_EMAIL))
    body = (await client.get(f"/api/v1/nodes/{node.id}/models", headers=headers)).json()
    assert body["default_model"] == {"runtime": "ollama", "name": "gone:1b"}
    assert body["default_installed"] is False
    assert body["used_when_blank"] == {"runtime": "ollama", "name": "qwen:8b"}
    embed, qwen, mystery = body["runtimes"][0]["models"]
    assert (embed["can_chat"], qwen["can_chat"], mystery["can_chat"]) == (False, True, None)
    assert qwen["tools"] and qwen["vision"] and qwen["thinking"]
    assert (qwen["size_gb"], qwen["context_length"]) == (5.0, 40960)
    assert mystery["tools"] is None

    unknown = await client.get(f"/api/v1/nodes/{uuid.uuid4()}/models", headers=headers)
    assert unknown.status_code == 404
    assert (await client.get(f"/api/v1/nodes/{node.id}/models")).status_code == 401


async def test_registration_keeps_the_default_and_drops_unreadable_details(
    client: AsyncClient, node_api_key: tuple, users: dict
) -> None:
    def body(info: object) -> dict:
        return {
            "name": "pc",
            "hardware_profile": {
                "cpu_model": "x",
                "cpu_cores": 4,
                "ram_gb": 16,
                "storage_gb": 100,
                "os": {"name": "Linux"},
                "runtimes": [{"name": "ollama", "models": ["a:1b"], "details": info}],
            },
        }

    key = {API_KEY_HEADER: node_api_key[0]}
    good = [details("a:1b", "completion", size_bytes=10)]
    first = await client.post("/api/v1/nodes/register", json=body(good), headers=key)
    assert first.status_code == 201, first.text
    headers = bearer(await login(client, ADMIN_EMAIL))
    url = f"/api/v1/nodes/{first.json()['id']}"
    choice = {"runtime": "ollama", "name": "a:1b"}
    await client.patch(url, json={"default_model": choice}, headers=headers)

    again = await client.post(
        "/api/v1/nodes/register", json=body([{"size_bytes": "huge"}]), headers=key
    )
    assert again.status_code == 200, again.text
    assert again.json()["default_model"] == choice
    listed = (await client.get(f"{url}/models", headers=headers)).json()
    assert listed["runtimes"][0]["models"][0]["name"] == "a:1b"


# --- rescan ---------------------------------------------------------------------


@respx.mock(assert_all_mocked=False)
async def test_rescan_reads_what_each_model_can_do(
    respx_mock, client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await make_node(db_session, "scan", models=["old:1b"])
    respx_mock.get("http://scan:8010/runtimes").mock(
        return_value=Response(
            200,
            json={
                "runtimes": [
                    {
                        "name": "ollama",
                        "version": "0.12.0",
                        "models": ["embed", "new:1b"],
                        "details": [details("embed", "embedding"), details("new:1b", "completion")],
                    }
                ]
            },
        )
    )
    headers = bearer(await login(client, ADMIN_EMAIL))
    response = await client.post(f"/api/v1/nodes/{node.id}/models/rescan", headers=headers)
    assert response.status_code == 200, response.text
    assert response.json() == {"models": ["embed", "new:1b"]}
    listed = (await client.get(f"/api/v1/nodes/{node.id}/models", headers=headers)).json()
    assert [m["can_chat"] for m in listed["runtimes"][0]["models"]] == [False, True]
    assert listed["used_when_blank"]["name"] == "new:1b"


@respx.mock(assert_all_mocked=False)
async def test_rescan_keeps_the_list_when_the_model_server_is_closed(
    respx_mock, client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await make_node(db_session, "scan", models=["old:1b"])
    message = "Ollama isn't answering at http://localhost:11434."
    respx_mock.get("http://scan:8010/runtimes").mock(
        return_value=Response(
            503, json={"detail": {"code": "runtime_not_answering", "message": message}}
        )
    )
    headers = bearer(await login(client, ADMIN_EMAIL))
    response = await client.post(f"/api/v1/nodes/{node.id}/models/rescan", headers=headers)
    assert response.status_code == 502
    assert message in response.text
    listed = (await client.get(f"/api/v1/nodes/{node.id}/models", headers=headers)).json()
    assert [m["name"] for m in listed["runtimes"][0]["models"]] == ["old:1b"]
