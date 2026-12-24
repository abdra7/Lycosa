"""How much a model thinks (ADR-069): the levels each plan offers, and the
chosen one on its way from a session's settings to the provider."""

import json

import httpx
import pytest
import respx

from app.llm import catalog, errors
from app.llm.adapters.claude_subscription import model_name
from app.llm.http import Connection
from app.llm.types import EFFORTS, LLMRequest, Message, ModelInfo
from tests.conftest import OPERATOR_EMAIL, bearer, login
from tests.llm_helpers import make_account
from tests.test_agent_cli import claude_account, claude_text
from tests.test_agent_sessions import (
    AGENT,
    ScriptedModel,
    new_session,
    reply,
    say,
    setup,  # noqa: F401 — pytest fixture
)
from tests.test_llm_claude_subscription import claude_node, connect

ALL = list(EFFORTS)
MODELS = f"{AGENT}/claude/models"


def offered(name: str, resolved: str | None, efforts=ALL, *, needs_credits=False) -> dict:
    return {"id": name, "resolved": resolved, "efforts": efforts, "credits": needs_credits}


CLAUDE_CODE = [
    offered("default", "claude-opus-5-6"),
    offered("opus", "claude-opus-5-6"),
    offered("fable", "claude-fable-5-2"),
    offered("sonnet", "claude-sonnet-5-6"),
    offered("haiku", "claude-haiku-5-5"),
]


def claude(**kw) -> Connection:
    from app.llm.netpolicy import local_policy, parse_networks

    networks = parse_networks("10.0.0.0/8,127.0.0.0/8")
    return Connection(
        provider="claude_subscription",
        base_url="http://10.0.0.5:8010",
        credential="agent-token",
        policy=local_policy(networks),
        **kw,
    )


async def claude_models(answer: httpx.Response) -> list[ModelInfo]:
    with respx.mock:
        respx.get("http://10.0.0.5:8010/claude/models").mock(return_value=answer)
        return await catalog.get("claude_subscription").list_models(claude())


# --- the Claude plan -----------------------------------------------------------------


async def test_the_claude_plan_lists_what_claude_code_offers_then_earlier_versions():
    models = await claude_models(httpx.Response(200, json={"plan": "pro", "models": CLAUDE_CODE}))
    assert [(m.id, m.display_name) for m in models] == [
        ("default", "Plan default (Claude Opus 5.6)"),
        ("opus", "Claude Opus 5.6 (latest)"),
        ("fable", "Claude Fable 5.2 (latest), needs usage credits"),
        ("sonnet", "Claude Sonnet 5.6 (latest)"),
        ("haiku", "Claude Haiku 5.5 (latest)"),
        ("claude-fable-5-1", "Claude Fable 5.1, needs usage credits"),
        ("claude-fable-5", "Claude Fable 5, needs usage credits"),
        ("claude-opus-5-5", "Claude Opus 5.5"),
        ("claude-opus-5", "Claude Opus 5"),
        ("claude-opus-4-8", "Claude Opus 4.8"),
        ("claude-opus-4-7", "Claude Opus 4.7"),
        ("claude-opus-4-6", "Claude Opus 4.6"),
        ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
        ("claude-sonnet-5", "Claude Sonnet 5"),
    ]
    levels = {m.id: m.effort_levels for m in models}
    assert levels["opus"] == levels["claude-opus-5-5"] == ALL
    assert levels["claude-opus-4-6"] == ["low", "medium", "high", "max"]


@pytest.mark.parametrize(
    ("plan", "needs_credits", "note"),
    [
        ("pro", False, ", needs usage credits"),
        ("max", False, ""),
        ("ultra", False, ""),
        ("max", True, ", needs usage credits"),
        ("team", False, ", can need usage credits"),
        (None, False, ", can need usage credits"),
    ],
)
async def test_a_model_that_can_cost_extra_says_so(plan, needs_credits, note):
    fable = offered("fable", "claude-fable-5-2", needs_credits=needs_credits)
    models = await claude_models(httpx.Response(200, json={"plan": plan, "models": [fable]}))
    assert models[0].display_name == f"Claude Fable 5.2 (latest){note}"


async def test_a_new_version_moves_the_old_one_down():
    newer = [offered("opus", "claude-opus-6")]
    models = await claude_models(httpx.Response(200, json={"plan": "max", "models": newer}))
    names = [m.display_name for m in models]
    assert names[0] == "Claude Opus 6 (latest)"
    assert "Claude Opus 5.6" in names and len(names) == len(set(names))


@pytest.mark.parametrize(
    "answer",
    [
        httpx.Response(404, json={"detail": "Not Found"}),  # an agent from before this
        httpx.Response(200, json={"plan": None, "models": []}),  # Claude Code said nothing
    ],
)
async def test_without_a_list_the_four_names_still_work(answer):
    models = await claude_models(answer)
    assert [m.id for m in models] == ["default", "sonnet", "opus", "haiku"]
    assert all(m.effort_levels == [] for m in models)  # so no effort is offered


def test_names_come_from_the_ids():
    assert model_name("claude-opus-5-6") == "Claude Opus 5.6"
    assert model_name("claude-fable-5") == "Claude Fable 5"
    assert model_name("claude-haiku-4-5-20251001") == "Claude Haiku 4.5"
    assert model_name("something-else") == "something-else"


@respx.mock
async def test_the_models_api_gives_the_levels(client, users, db_session):
    headers = bearer(await login(client, OPERATOR_EMAIL))
    node = await claude_node(db_session)
    account = (await connect(client, headers, node.id)).json()["id"]
    respx.get("http://claude-node:8010/claude/models").mock(
        return_value=httpx.Response(200, json={"plan": "max", "models": CLAUDE_CODE})
    )
    listed = (await client.get(f"/api/v1/llm/accounts/{account}/models", headers=headers)).json()
    opus = next(m for m in listed["models"] if m["id"] == "opus")
    assert opus["effort_levels"] == ALL


# --- the other plans -----------------------------------------------------------------


def conn(provider: str) -> Connection:
    return Connection(
        provider=provider, base_url=catalog.spec(provider).default_base_url, credential="k" * 24
    )


def ask(model: str, effort: str | None) -> LLMRequest:
    return LLMRequest(
        model=model, messages=[Message(role="user", content="hi")], reasoning_effort=effort
    )


ANSWER = {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}


@respx.mock
async def test_a_chatgpt_plan_offers_the_levels_of_its_own_list():
    respx.get("https://api.openai.com/v1/models").mock(
        return_value=httpx.Response(
            200,
            json={
                "models": [
                    {
                        "slug": "gpt-6.3-astra",
                        "visibility": "list",
                        "supported_reasoning_levels": [
                            {"effort": e, "description": "x"} for e in [*ALL, "ultra"]
                        ],
                    },
                    {"slug": "plain", "visibility": "list"},
                ]
            },
        )
    )
    astra, plain = await catalog.get("chatgpt").list_models(conn("chatgpt"))
    assert astra.effort_levels == ALL  # only the ones Lycosa can name
    assert plain.effort_levels == []
    payload = catalog.get("chatgpt").build_payload(ask("gpt-6.3-astra", "xhigh"))
    assert payload["reasoning"] == {"effort": "xhigh"}


@respx.mock
async def test_opencode_offers_the_levels_of_its_own_list():
    respx.get("https://opencode.ai/inference/v1/models").mock(
        return_value=httpx.Response(
            200,
            json={
                "data": [
                    {
                        "id": "glm-5.3",
                        "type": "chat",
                        "capabilities": {
                            "reasoning": {"supported": True, "effort": ["low", "high", "max"]}
                        },
                    },
                    {"id": "kimi-k3", "type": "chat"},
                ]
            },
        )
    )
    adapter = catalog.get("opencode_go")
    glm, kimi = await adapter.list_models(conn("opencode_go"))
    assert (glm.effort_levels, kimi.effort_levels) == (["low", "high", "max"], [])
    route = respx.post(f"{catalog.spec('opencode_go').default_base_url}/chat/completions").mock(
        return_value=httpx.Response(200, json=ANSWER)
    )
    await adapter.generate(conn("opencode_go"), ask("glm-5.3", "max"))
    assert json.loads(route.calls.last.request.content)["reasoning_effort"] == "max"


@respx.mock
async def test_glm_has_the_documented_levels_and_thinks_when_one_is_chosen():
    base = catalog.spec("zai_coding").default_base_url
    ids = ["glm-5.4", "glm-5.3", "glm-5.3-flash", "glm-5.2", "glm-5.1", "glm-4.7"]
    respx.get(f"{base}/models").mock(
        return_value=httpx.Response(200, json={"data": [{"id": i} for i in ids]})
    )
    adapter = catalog.get("zai_coding")
    models = await adapter.list_models(conn("zai_coding"))
    assert [m.effort_levels for m in models] == [
        ["low", "high", "max"],
        ["low", "high", "max"],
        ["low", "high", "max"],
        ["high", "max"],
        [],
        [],
    ]
    route = respx.post(f"{base}/chat/completions").mock(
        return_value=httpx.Response(200, json=ANSWER)
    )
    await adapter.generate(conn("zai_coding"), ask("glm-5.4", "low"))
    sent = json.loads(route.calls.last.request.content)
    assert sent["reasoning_effort"] == "low" and sent["thinking"] == {"type": "enabled"}
    await adapter.generate(conn("zai_coding"), ask("glm-5.4", None))
    sent = json.loads(route.calls.last.request.content)
    assert "reasoning_effort" not in sent and "thinking" not in sent


@pytest.mark.parametrize("provider", ["alibaba_coding_plan", "alibaba_token_plan", "commandcode"])
async def test_plans_that_document_no_effort_refuse_one(provider):
    with pytest.raises(errors.UnsupportedCapabilityError):
        catalog.get(provider).check_request(ask("m", "high"))


def test_a_level_that_a_model_lacks_is_refused_with_the_ones_it_has():
    adapter = catalog.get("claude_subscription")
    known = ModelInfo(provider="x", id="m", effort_levels=["low", "high"])
    adapter.check_request(ask("m", "high"), known)
    adapter.check_request(ask("m", "max"))  # nothing known: Claude Code decides
    with pytest.raises(errors.UnsupportedCapabilityError, match="low, high"):
        adapter.check_request(ask("m", "max"), known)
    # an API that takes three levels isn't sent a fourth
    with pytest.raises(errors.UnsupportedCapabilityError, match="low, medium, high"):
        catalog.get("ollama").check_request(ask("m", "max"))


# --- from a session's settings to the model ------------------------------------------


async def test_a_claude_agent_uses_the_sessions_effort(client, setup, db_session):  # noqa: F811
    account_id = await claude_account(client, setup, db_session)
    with respx.mock(assert_all_called=False) as mock:
        created = await new_session(
            client,
            setup,
            mock,
            mode="autonomous",
            account_id=account_id,
            cloud_consent=True,
            model="claude-opus-5-5",
            reasoning_effort="xhigh",
        )
        assert created.status_code == 201, created.text
        assert created.json()["settings"]["reasoning_effort"] == "xhigh"
        complete = mock.post(f"{AGENT}/claude/complete").mock(return_value=claude_text("Done."))
        await say(client, setup, created.json()["id"], "hi")
    sent = json.loads(complete.calls.last.request.content)
    assert (sent["model"], sent["effort"]) == ("claude-opus-5-5", "xhigh")


async def test_native_tools_use_it_and_can_go_back(client, setup, monkeypatch):  # noqa: F811
    model = ScriptedModel(monkeypatch, reply("one"), reply("two"))
    with respx.mock(assert_all_called=False) as mock:
        created = await new_session(client, setup, mock, reasoning_effort="low")
        body = created.json()
        await say(client, setup, body["id"], "hi")
        patched = await client.patch(
            f"/api/v1/cli/sessions/{body['cli']}",
            headers=setup.headers,
            json={"settings": {**body["settings"], "reasoning_effort": None}},
        )
        assert patched.status_code == 200, patched.text
        await say(client, setup, body["id"], "again")
    assert [r.reasoning_effort for r in model.requests] == ["low", None]


async def test_a_plain_task_takes_it_with_an_account_only(client, users, db_session):
    headers = bearer(await login(client, OPERATOR_EMAIL))
    account = await make_account(db_session, "openai", owner=users["operator"].id)
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post("https://api.openai.com/v1/chat/completions").mock(
            return_value=httpx.Response(200, json=ANSWER)
        )
        task = {"prompt": "x", "llm_account_id": str(account.id), "model": "gpt-x"}
        done = await client.post(
            "/api/v1/tasks", headers=headers, json={**task, "reasoning_effort": "high"}
        )
        assert done.status_code in (200, 201, 202), done.text
    assert json.loads(route.calls.last.request.content)["reasoning_effort"] == "high"
    for bad in ({"reasoning_effort": "high"}, {**task, "reasoning_effort": "huge"}):
        refused = await client.post("/api/v1/tasks", headers=headers, json={"prompt": "x", **bad})
        assert refused.status_code == 422
