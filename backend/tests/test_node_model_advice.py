"""What the user says a model can do, whether it fits, and what a computer
without a model needs (Sprint 18, phases 3b, 3c and 3e)."""

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import API_KEY_HEADER
from app.models import AuditLog, Node
from app.services import node_models
from app.services.model_fit import fit_of_file, machine_from
from tests.conftest import ADMIN_EMAIL, bearer, login, make_node
from tests.test_model_fit import hardware
from tests.test_node_models import details, program, with_programs

GB = 10**9


async def admin(client: AsyncClient) -> dict:
    return bearer(await login(client, ADMIN_EMAIL))


def models_of(listing: dict) -> dict[str, dict]:
    return {m["name"]: m for r in listing["runtimes"] for m in r["models"]}


# --- abilities the program doesn't tell --------------------------------------------


async def test_the_user_says_what_a_model_can_do(
    client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await with_programs(
        db_session, "pc", program("vllm", "vLLM", details("qwen"), details("embed"))
    )
    url, headers = f"/api/v1/nodes/{node.id}/models", await admin(client)
    before = models_of((await client.get(url, headers=headers)).json())
    assert before["qwen"]["can_chat"] is None and not before["qwen"]["set_by_you"]

    async def say(name: str, abilities: list[str] | None):
        body = {"runtime": "vllm", "name": name, "abilities": abilities}
        return await client.put(f"{url}/abilities", json=body, headers=headers)

    said = await say("qwen", ["completion", "tools"])
    assert said.status_code == 200, said.text
    qwen = models_of(said.json())["qwen"]
    assert (qwen["can_chat"], qwen["tools"], qwen["vision"]) == (True, True, False)
    assert qwen["set_by_you"]
    embed = models_of((await say("embed", [])).json())["embed"]
    assert embed["can_chat"] is False  # it can do none of these
    # a model that can't answer is never the one that runs by itself
    listing = (await client.get(url, headers=headers)).json()
    assert listing["used_when_blank"]["name"] == "qwen"

    assert models_of((await say("embed", None)).json())["embed"]["can_chat"] is None
    actions = (await db_session.scalars(select(AuditLog.action))).all()
    assert actions.count("node.model.abilities") == 3


async def test_what_the_program_says_wins_over_the_user(
    client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await with_programs(db_session, "pc", program("jan", "Jan", details("m")))
    url, headers = f"/api/v1/nodes/{node.id}/models", await admin(client)
    body = {"runtime": "jan", "name": "m", "abilities": ["completion", "tools"]}
    assert (await client.put(f"{url}/abilities", json=body, headers=headers)).status_code == 200

    node.hardware_profile = {"runtimes": [program("jan", "Jan", details("m", "completion"))]}
    await db_session.commit()
    model = models_of((await client.get(url, headers=headers)).json())["m"]
    assert model["tools"] is False and not model["set_by_you"]
    refused = await client.put(f"{url}/abilities", json=body, headers=headers)
    assert refused.status_code == 422 and "Jan already says" in refused.text


@pytest.mark.parametrize(
    "wrong",
    [{"name": "gone"}, {"runtime": "ollama"}, {"abilities": ["fly"]}, {"more": 1}],
)
async def test_wrong_abilities_are_refused(
    client: AsyncClient, db_session: AsyncSession, users: dict, wrong: dict
) -> None:
    node = await with_programs(db_session, "pc", program("jan", "Jan", details("m")))
    body = {"runtime": "jan", "name": "m", "abilities": ["completion"], **wrong}
    url = f"/api/v1/nodes/{node.id}/models/abilities"
    assert (await client.put(url, json=body, headers=await admin(client))).status_code == 422


async def test_abilities_stay_after_the_computer_registers_again(
    client: AsyncClient, node_api_key: tuple, users: dict, db_session: AsyncSession
) -> None:
    profile = {
        "cpu_model": "x",
        "cpu_cores": 4,
        "ram_gb": 16,
        "storage_gb": 100,
        "os": {"name": "Linux"},
        "runtimes": [program("vllm", "vLLM", details("qwen"))],
        "extra": {"agent_capabilities": {"models_limited": True}},
    }
    body = {
        "name": "pc",
        "hardware_profile": profile,
        "agent_url": "http://10.0.0.9:8010",
        "agent_token": "t" * 40,
    }
    key = {API_KEY_HEADER: node_api_key[0]}
    node_id = (await client.post("/api/v1/nodes/register", json=body, headers=key)).json()["id"]
    url, headers = f"/api/v1/nodes/{node_id}/models", await admin(client)
    said = {"runtime": "vllm", "name": "qwen", "abilities": ["completion"]}
    await client.put(f"{url}/abilities", json=said, headers=headers)
    await client.post("/api/v1/nodes/register", json=body, headers=key)
    listing = (await client.get(url, headers=headers)).json()
    assert models_of(listing)["qwen"]["can_chat"] is True
    assert listing["limited"] is True  # its owner allows only some models


# --- does it fit -------------------------------------------------------------------


def test_a_models_file_against_the_memory_of_the_computer() -> None:
    cpu_only = machine_from(hardware("cpu_only_linux"))
    small, huge = 1 * GB, 900 * GB
    assert fit_of_file(small, cpu_only) == "cpu"
    assert fit_of_file(huge, cpu_only) == "no"
    card = machine_from(hardware("two_vendors_linux"))
    assert fit_of_file(small, card) == "gpu"
    assert fit_of_file(huge, card) == "no"
    between = int((card.pool.usable_gib + 0.5) * 2**30)
    assert fit_of_file(between, card) == "partial"


async def test_each_model_says_whether_it_fits(
    client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await with_programs(
        db_session,
        "pc",
        program(
            "ollama",
            "Ollama",
            details("small", "completion", size_bytes=GB),
            details("huge", "completion", size_bytes=900 * GB),
            details("cloud", "completion", size_bytes=900 * GB, remote=True),
            details("unknown", "completion"),
        ),
    )
    node.hardware_profile = {**node.hardware_profile, "ram_gb": 32, "cpu_model": "x"}
    await db_session.commit()
    url = f"/api/v1/nodes/{node.id}/models"
    models = models_of((await client.get(url, headers=await admin(client))).json())
    fits = {name: m["fit"] for name, m in models.items()}
    assert fits == {"small": "cpu", "huge": "no", "cloud": None, "unknown": None}


# --- a computer without a model ------------------------------------------------------


async def test_a_computer_says_whether_it_has_a_model(
    client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    chat, embed = details("m", "completion"), details("e", "embedding")
    ready = await with_programs(db_session, "ready", program("jan", "Jan", chat))
    await with_programs(db_session, "embeds", program("ollama", "Ollama", embed))
    await with_programs(db_session, "none")
    closed = program("ollama", "Ollama", chat, state="not_answering")
    await with_programs(db_session, "closed", closed, health={"ollama": False})
    off = await make_node(db_session, "off", status="offline")
    headers = await admin(client)

    async def has_model() -> dict[str, bool | None]:
        nodes = (await client.get("/api/v1/nodes", headers=headers)).json()
        return {n["name"]: n["has_model"] for n in nodes}

    said = await has_model()
    assert said == {"ready": True, "embeds": False, "none": False, "closed": False, "off": None}
    one = await client.get(f"/api/v1/nodes/{off.id}", headers=headers)
    assert one.json()["has_model"] is None

    # a model appears, from any program: ready without another step
    node = await db_session.scalar(select(Node).where(Node.name == "none"))
    node.hardware_profile = {"runtimes": [program("lmstudio", "LM Studio", chat)]}
    await db_session.commit()
    assert (await has_model())["none"] is True
    assert ready.name == "ready"


async def test_the_advice_knows_the_programs_of_the_computer(
    client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    closed = "LM Studio is installed, but its server isn't running. Run there: lms server start"
    node = await with_programs(
        db_session,
        "pc",
        program("lmstudio", "LM Studio", state="not_started", message=closed),
        program("ollama", "Ollama", state="no_models"),
        program("vllm", "vLLM", state="no_models"),
    )
    url, headers = f"/api/v1/nodes/{node.id}", await admin(client)
    advice = (await client.get(f"{url}/recommendations", headers=headers)).json()["programs"]
    assert {p["id"]: p["takes"] for p in advice} == {
        "lmstudio": "gguf",
        "ollama": "ollama",
        "vllm": "none",
    }
    listing = (await client.get(f"{url}/models", headers=headers)).json()
    told = {r["name"]: (r["answering"], r["message"]) for r in listing["runtimes"]}
    assert told["lmstudio"] == (False, closed)  # the next step, not only "isn't answering"
    bare = await with_programs(db_session, "bare")
    answer = await client.get(f"/api/v1/nodes/{bare.id}/recommendations", headers=headers)
    assert answer.json()["programs"] == []
    assert {"ollama", "lmstudio", "llama.cpp"} == answer.json()["runtime_downloads"].keys()


async def test_a_computer_without_any_program_isnt_told_to_start_ollama(
    client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await with_programs(db_session, "bare", health={"ollama": False})
    assert "Start Ollama there" in node_models.refusal(node, None)  # an older agent
    node.hardware_profile = {"runtimes": [], "extra": {"agent_capabilities": {"local_chat": True}}}
    await db_session.commit()
    said = node_models.refusal(node, None)
    assert said.startswith("bare has no program that runs models. Install one there")


async def test_a_missing_model_may_be_one_the_owner_keeps(
    client: AsyncClient, db_session: AsyncSession, users: dict
) -> None:
    node = await with_programs(db_session, "pc", program("jan", "Jan", details("a", "completion")))
    assert "press Rescan models" in node_models.refusal(node, "b")
    limit = {"agent_capabilities": {"models_limited": True}}
    node.hardware_profile = {**node.hardware_profile, "extra": limit}
    said = node_models.refusal(node, "b")
    assert "its owner doesn't let Lycosa use it" in said and "Lycosa may use: a." in said
