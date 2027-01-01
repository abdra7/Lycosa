"""Claude subscription runtime (ADR-032): runs a fake Claude Code CLI."""

import json
import sys
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient

from lycosa_agent.config import AgentSettings
from lycosa_agent.executor import AGENT_TOKEN_HEADER, OWNER_HEADER, create_app
from lycosa_agent.main import _claude_runtime, _with_capabilities
from lycosa_agent.netcheck import Problem
from lycosa_agent.runtimes.chat import ChatMessage, SeeingMessage
from lycosa_agent.runtimes.claude_code import (
    ClaudeCodeRuntime,
    ClaudeRuntimeError,
    classify_failure,
    render_prompt,
)
from tests.test_executor import TOKEN, FakeAdapter

FAKE_CLI = [sys.executable, str(Path(__file__).with_name("fake_claude.py"))]
OWNER = "owner@example.com"


def _exists(path: str) -> bool:
    return Path(path).exists()


def runtime(**kwargs) -> ClaudeCodeRuntime:
    return ClaudeCodeRuntime(command=FAKE_CLI, **kwargs)


def user(text: str) -> list[ChatMessage]:
    return [ChatMessage(role="user", content=text)]


def blocks_of(stdin: str) -> list[dict]:
    """What Claude Code was given to read: one user message of blocks."""
    line = json.loads(stdin)
    assert line["type"] == "user" and line["message"]["role"] == "user"
    return line["message"]["content"]


async def collect(rt: ClaudeCodeRuntime, messages, model: str = "default") -> list[dict]:
    return [event async for event in rt.stream(messages, model)]


@pytest.fixture
def record(tmp_path, monkeypatch) -> Path:
    path = tmp_path / "record.json"
    monkeypatch.setenv("FAKE_CLAUDE_RECORD", str(path))
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "ok")
    return path


async def test_stream_yields_normalized_events(record) -> None:
    events = await collect(runtime(), user("hi"))
    assert events[0] == {"type": "start", "model": "claude-test-5"}
    assert [e["text"] for e in events if e["type"] == "text"] == ["Hel", "lo"]
    usage = next(e for e in events if e["type"] == "usage")
    assert usage == {
        "type": "usage",
        "input_tokens": 712,
        "cached_tokens": 10,  # of these; they cost the plan a tenth
        "cache_write_tokens": 700,
        "list_cost_usd": 0.0123,  # with an API key; on a plan nobody pays it
        "output_tokens": 4,
    }
    assert events[-1] == {"type": "finish", "reason": "stop", "model": "claude-test-5"}


def result(**more) -> list[dict]:
    event = {"type": "result", "subtype": "success", "result": "x", "usage": {}, **more}
    return ClaudeCodeRuntime._result_events(event, True, "claude-test-5")


def test_the_model_that_wrote_the_answer_is_named() -> None:
    """A small model can help beside it, and can stand first in the list."""
    used = {"claude-small-1": {"outputTokens": 3}, "claude-big-2": {"outputTokens": 900}}
    assert result(modelUsage=used)[-1]["model"] == "claude-big-2"
    assert result(modelUsage={"claude-only-3": None})[-1]["model"] == "claude-only-3"
    assert result(modelUsage={})[-1]["model"] == "claude-test-5"


@pytest.mark.parametrize("said", [None, "0.5", True, -1, float("nan"), float("inf")])
def test_a_cost_that_is_no_number_is_left_out(said) -> None:
    assert result(total_cost_usd=said)[0]["list_cost_usd"] is None
    assert result(total_cost_usd=0)[0]["list_cost_usd"] == 0


async def test_call_runs_locked_down_in_an_empty_directory(record, monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-pass")
    await collect(runtime(), user("the prompt"), model="sonnet")
    seen = json.loads(record.read_text(encoding="utf-8"))
    argv = seen["argv"]
    for flag in ("-p", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
        assert flag in argv
    assert argv[argv.index("--tools") + 1] == ""  # every tool disabled
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert argv[argv.index("--model") + 1] == "sonnet"
    # the prompt never goes on the command line
    assert blocks_of(seen["stdin"]) == [{"type": "text", "text": "the prompt"}]
    assert "the prompt" not in " ".join(argv)
    assert seen["cwd_entries"] == ["system-prompt.txt"]
    assert seen["api_key_in_env"] is False  # the plan is used, not an API key
    assert not _exists(seen["cwd"])  # temporary directory removed
    # Claude Code tells the model its working directory; the name must not
    # suggest a project (Sprint 14 live QA: "the directory is lycosa-claude…")
    name = Path(seen["cwd"]).name.lower()
    assert "lycosa" not in name and "claude" not in name


async def test_default_model_passes_no_model_flag(record) -> None:
    await collect(runtime(), user("x"))
    assert "--model" not in json.loads(record.read_text(encoding="utf-8"))["argv"]


async def test_effort_is_passed_on(record, monkeypatch) -> None:
    monkeypatch.setenv("CLAUDE_CODE_EFFORT_LEVEL", "low")  # would win over the flag
    events = [e async for e in runtime().stream(user("x"), "opus", "max")]
    assert events[-1]["type"] == "finish"
    seen = json.loads(record.read_text(encoding="utf-8"))
    assert seen["argv"][seen["argv"].index("--effort") + 1] == "max"
    assert seen["effort_in_env"] is False
    await collect(runtime(), user("x"))
    assert "--effort" not in json.loads(record.read_text(encoding="utf-8"))["argv"]


async def test_models_are_claude_codes_own_list_without_identity(record) -> None:
    answer = await runtime().models()
    assert answer["plan"] == "pro"
    levels = ["low", "medium", "high", "xhigh", "max"]
    assert answer["models"] == [
        {"id": "default", "resolved": "claude-opus-5-6", "efforts": levels, "credits": False},
        {"id": "opus", "resolved": "claude-opus-5-6", "efforts": levels, "credits": False},
        {"id": "fable", "resolved": "claude-fable-5-2", "efforts": levels, "credits": True},
        {"id": "haiku", "resolved": "claude-haiku-4-5", "efforts": [], "credits": False},
    ]
    assert "owner@example.com" not in json.dumps(answer) and "org-secret" not in json.dumps(answer)
    seen = json.loads(record.read_text(encoding="utf-8"))
    # only the question itself: no prompt, so nothing of the plan is used
    assert seen["request"]["request"] == {"subtype": "initialize"}
    for flag in ("-p", "--safe-mode", "--strict-mcp-config", "--no-session-persistence"):
        assert flag in seen["argv"]


@pytest.mark.parametrize("mode", ["no_result", "hang"])
async def test_no_model_list_is_an_empty_one(record, monkeypatch, mode) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    monkeypatch.setattr("lycosa_agent.runtimes.claude_code.STATUS_TIMEOUT_SECONDS", 1.0)
    assert (await runtime().models())["models"] == []


async def test_plan_usage_is_kept_without_identity(record) -> None:
    rt = runtime()
    await collect(rt, user("x"))
    assert rt.last_plan_usage == {
        "status": "allowed",
        "windows": {"five_hour": {"utilization": 0.07, "resets_at": 1792068000}},
    }
    assert "should-not-leak" not in json.dumps(rt.last_plan_usage)


@pytest.mark.parametrize(
    ("mode", "code"),
    [("not_signed_in", "not_signed_in"), ("usage_limit", "usage_limit"), ("no_result", "failed")],
)
async def test_failures_become_public_error_codes(record, monkeypatch, mode, code) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", mode)
    events = await collect(runtime(), user("x"))
    error = events[-1]
    assert error["type"] == "error" and error["code"] == code
    assert "/login" not in error["message"]  # fixed messages, never the CLI's text


async def test_timeout_kills_the_cli(record, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "hang")
    events = await collect(runtime(timeout_seconds=1), user("x"))
    assert events[-1]["code"] == "timeout"


async def test_a_hard_thinking_call_gets_more_time(record, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "slow")
    claude = runtime(timeout_seconds=1)
    for effort, last in (("high", "finish"), ("low", "error")):
        events = [e async for e in claude.stream(user("x"), "opus", effort)]
        assert events[-1]["type"] == last, events


async def test_output_cap(record, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "big")
    monkeypatch.setattr("lycosa_agent.runtimes.claude_code.MAX_OUTPUT_CHARS", 1000)
    events = await collect(runtime(), user("x"))
    assert events[-1]["code"] == "output_too_large"


async def test_missing_binary_reports_not_installed() -> None:
    rt = ClaudeCodeRuntime("definitely-not-a-real-claude-binary")
    events = await collect(rt, user("x"))
    assert events == [
        {
            "type": "error",
            "code": "not_installed",
            "message": "Claude Code is not installed on this node",
        }
    ]
    status = await rt.status()
    assert status["installed"] is False and status["signed_in"] is False


@pytest.mark.skipif(sys.platform == "win32", reason="writes a POSIX launcher")
async def test_claude_is_found_where_its_installer_puts_it(record, tmp_path, monkeypatch) -> None:
    """A desktop app's PATH often lacks ~/.local/bin, which Anthropic's
    installer uses on every system."""
    home = tmp_path / "home"
    launcher = home / ".local" / "bin" / "claude"
    launcher.parent.mkdir(parents=True)
    launcher.write_text(f'#!/bin/sh\nexec "{FAKE_CLI[0]}" "{FAKE_CLI[1]}" "$@"\n')
    launcher.chmod(0o755)
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    rt = ClaudeCodeRuntime()
    assert rt._command() == [str(launcher)]
    assert (await rt.status())["installed"]


def test_a_named_binary_is_never_replaced_by_another(tmp_path, monkeypatch) -> None:
    home = tmp_path / "home"
    (home / ".local" / "bin").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", lambda: home)
    with pytest.raises(ClaudeRuntimeError):
        ClaudeCodeRuntime(str(tmp_path / "my-claude"))._command()


async def test_status_reports_plan_but_never_identity(record) -> None:
    status = await runtime().status()
    assert status["installed"] and status["signed_in"]
    assert status["version"] == "2.1.300"
    assert status["auth_method"] == "subscription" and status["plan"] == "pro"
    dumped = json.dumps(status)
    assert "owner@example.com" not in dumped and "org-secret" not in dumped


async def test_status_signed_out(record, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "signed_out")
    status = await runtime().status()
    assert status["installed"] and not status["signed_in"]
    assert status["auth_method"] == "none" and status["plan"] is None


def test_render_prompt_single_and_multi_turn() -> None:
    system, blocks = render_prompt([ChatMessage(role="system", content="Be brief."), *user("Hi")])
    assert blocks == [{"type": "text", "text": "Hi"}]
    assert system.startswith("Be brief.")
    assert "own tools are turned off" in system and "working directory" in system
    # Lycosa's prompt-JSON tools (Sprint 17 §13) must not be contradicted
    assert "no tools" not in system and "described above" in system
    system, blocks = render_prompt(
        [
            ChatMessage(role="user", content="Hi"),
            ChatMessage(role="assistant", content="Hello!"),
            ChatMessage(role="user", content="And now?"),
        ]
    )
    assert system.startswith("You are a helpful assistant.")
    prompt = "".join(b["text"] for b in blocks)
    assert (
        prompt.index("<user>\nHi")
        < prompt.index("<assistant>\nHello!")
        < prompt.index("<user>\nAnd now?")
    )


async def test_a_step_repeats_the_one_before_it_word_for_word(record) -> None:
    """F-40: each step sent the whole conversation as one text, with a changing
    folder name behind it. Nothing of it was ever found in the cache again, so an
    agent paid the full price for everything at every step."""
    said = [
        ChatMessage(role="user" if i % 2 == 0 else "assistant", content=f"message {i} " * 50)
        for i in range(9)
    ]
    steps = []
    for length in (3, 5, 7, 9):
        await collect(runtime(), said[:length])
        steps.append(blocks_of(json.loads(record.read_text(encoding="utf-8"))["stdin"]))
    for before, after in zip(steps, steps[1:], strict=False):
        assert [b["text"] for b in after[: len(before)]] == [b["text"] for b in before]
        assert len(after) - len(before) <= 20  # the cache looks back this far
    for blocks in steps:  # the end of what comes again is marked, and nothing else
        assert blocks[-1]["cache_control"] == {"type": "ephemeral"}
        assert not any("cache_control" in b for b in blocks[:-1])


async def test_all_marks_of_a_plan_are_for_the_same_time(record) -> None:
    """F-41: on a plan Claude Code marks its own parts for an hour, and Anthropic
    refuses a mark for an hour after one for five minutes, which is ours."""
    await collect(runtime(), [*user("a"), ChatMessage(role="assistant", content="b"), *user("c")])
    assert json.loads(record.read_text(encoding="utf-8"))["short_cache"] == "1"


async def test_a_refused_mark_costs_the_saving_and_not_the_answer(record, monkeypatch) -> None:
    """Another Claude Code may set its marks differently: then it goes without ours."""
    monkeypatch.setenv("FAKE_CLAUDE_MODE", "refuses_marks")
    said = [*user("a"), ChatMessage(role="assistant", content="b"), *user("c")]
    rt = runtime()
    for _ in range(2):
        events = await collect(rt, said)
        assert events[-1]["type"] == "finish" and not any(e["type"] == "error" for e in events)
    assert rt.marks is False  # the next step doesn't try it again


def test_classify_failure() -> None:
    assert classify_failure("Invalid API key · Please run /login") == "not_signed_in"
    assert classify_failure("", 429) == "usage_limit"
    assert classify_failure("model claude-x not found") == "model_unavailable"
    assert classify_failure("boom") == "failed"


# --- executor endpoints ------------------------------------------------------------


def client_for(claude: ClaudeCodeRuntime | None, owner: str = OWNER) -> AsyncClient:
    app = create_app(FakeAdapter(), token=TOKEN, claude=claude, claude_owner=owner)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://agent")


def headers(owner: str | None = OWNER) -> dict[str, str]:
    out = {AGENT_TOKEN_HEADER: TOKEN}
    if owner is not None:
        out[OWNER_HEADER] = owner
    return out


async def test_complete_streams_ndjson_for_the_owner(record) -> None:
    async with client_for(runtime()) as client:
        response = await client.post(
            "/claude/complete",
            json={"model": "haiku", "messages": [{"role": "user", "content": "hi"}]},
            headers=headers("Owner@Example.com"),  # case-insensitive email match
        )
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/x-ndjson")
    events = [json.loads(line) for line in response.text.splitlines()]
    assert "".join(e.get("text", "") for e in events if e["type"] == "text") == "Hello"


async def test_complete_requires_agent_token(record) -> None:
    async with client_for(runtime()) as client:
        response = await client.post(
            "/claude/complete",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers={OWNER_HEADER: OWNER},
        )
    assert response.status_code == 401


@pytest.mark.parametrize("owner", [None, "someone-else@example.com"])
async def test_complete_refuses_other_users(record, owner) -> None:
    async with client_for(runtime()) as client:
        response = await client.post(
            "/claude/complete",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers=headers(owner),
        )
    assert response.status_code == 403
    assert not record.exists()  # the CLI never ran


async def test_complete_rejects_flag_like_model(record) -> None:
    async with client_for(runtime()) as client:
        response = await client.post(
            "/claude/complete",
            json={
                "model": "--dangerously-skip-permissions",
                "messages": [{"role": "user", "content": "x"}],
            },
            headers=headers(),
        )
    assert response.status_code == 422


async def test_models_and_effort_are_for_the_owner(record) -> None:
    async with client_for(runtime()) as client:
        mine = await client.get("/claude/models", headers=headers())
        other = await client.get("/claude/models", headers=headers("x@example.com"))
        said = {"messages": [{"role": "user", "content": "x"}], "model": "claude-opus-5-5"}
        good = await client.post(
            "/claude/complete", headers=headers(), json={**said, "effort": "xhigh"}
        )
        bad = await client.post(
            "/claude/complete", headers=headers(), json={**said, "effort": "--model"}
        )
    assert mine.status_code == 200 and mine.json()["models"][0]["id"] == "default"
    assert other.status_code == 403
    assert good.status_code == 200 and bad.status_code == 422
    argv = json.loads(record.read_text(encoding="utf-8"))["argv"]
    assert argv[argv.index("--effort") + 1] == "xhigh"
    assert argv[argv.index("--model") + 1] == "claude-opus-5-5"


async def test_a_command_of_claude_code_is_run_by_it_and_names_nobody(record, monkeypatch) -> None:
    async with client_for(runtime()) as client:
        offered = await client.get("/claude/commands", headers=headers())
        usage = await client.post("/claude/commands/usage", headers=headers())
        # it has this one, but Lycosa doesn't offer it: nobody saw that it does something
        unknown = await client.post("/claude/commands/context", headers=headers())
        other = await client.post("/claude/commands/usage", headers=headers("x@example.com"))
        monkeypatch.setenv("FAKE_CLAUDE_MODE", "no_commands")
        none = await client.get("/claude/commands", headers=headers())
        gone = await client.post("/claude/commands/usage", headers=headers())
    assert offered.json() == {"commands": [{"name": "usage", "description": "Show plan limits"}]}
    assert usage.json() == {"text": "Current session: 27% used (…)"}
    assert (unknown.status_code, other.status_code, gone.status_code) == (404, 403, 404)
    assert none.json() == {"commands": []}


async def test_disabled_runtime(record) -> None:
    async with client_for(None) as client:
        status = await client.get("/claude/status", headers=headers())
        complete = await client.post(
            "/claude/complete",
            json={"messages": [{"role": "user", "content": "hi"}]},
            headers=headers(),
        )
    assert status.json() == {"enabled": False, "owner_matches": False}
    assert complete.status_code == 404


async def test_status_endpoint_reports_owner_match(record) -> None:
    async with client_for(runtime()) as client:
        mine = (await client.get("/claude/status", headers=headers())).json()
        other = (await client.get("/claude/status", headers=headers("x@example.com"))).json()
    assert mine["owner_matches"] is True and mine["signed_in"] is True
    assert other["owner_matches"] is False


# --- configuration -------------------------------------------------------------------


def test_runtime_off_by_default() -> None:
    settings = AgentSettings(_env_file=None)
    assert _claude_runtime(settings) is None
    caps = _with_capabilities({}, settings)["extra"]["agent_capabilities"]
    assert caps["claude_subscription"] is False


def test_enabling_requires_an_owner() -> None:
    with pytest.raises(Problem, match="OWNER"):
        _claude_runtime(AgentSettings(_env_file=None, claude_subscription=True))
    settings = AgentSettings(
        _env_file=None, claude_subscription=True, claude_subscription_owner=OWNER
    )
    assert isinstance(_claude_runtime(settings), ClaudeCodeRuntime)
    assert _with_capabilities({}, settings)["extra"]["agent_capabilities"]["claude_subscription"]


# --- pictures (ADR-080) -----------------------------------------------------------------

LOOK = json.loads((Path(__file__).parent / "fixtures" / "look.json").read_text("utf-8"))
PNG = LOOK["picture"]["base64"]
PICTURE = {"type": "image", "media_type": "image/png", "data": PNG}
IMAGE_BLOCK = {
    "type": "image",
    "source": {"type": "base64", "media_type": "image/png", "data": PNG},
}


def seen_talk() -> list[SeeingMessage]:
    said = {"type": "text", "text": "Result of browser_look (call a):\nPicture of github.com"}
    return [
        SeeingMessage(role="user", content="What does the page show?"),
        SeeingMessage(role="assistant", content='{"tool": "browser_look", "arguments": {}}'),
        SeeingMessage(role="user", content=[said, PICTURE]),
    ]


async def test_claude_code_gets_the_picture_byte_for_byte(record) -> None:
    events = await collect(runtime(), seen_talk())
    assert events[-1]["type"] == "finish"
    blocks = blocks_of(json.loads(record.read_text(encoding="utf-8"))["stdin"])
    assert [b["type"] for b in blocks] == ["text", "text", "text", "text", "image", "text"]
    assert blocks[-2] == IMAGE_BLOCK
    assert blocks[-3]["text"].startswith("\n<user>\nResult of browser_look")
    # the mark for the cache stays on the last block, and only there
    assert blocks[-1] == {
        "type": "text",
        "text": "\n</user>",
        "cache_control": {"type": "ephemeral"},
    }
    assert not any("cache_control" in b for b in blocks[:-1])


async def test_one_question_with_a_picture_is_no_transcript(record) -> None:
    asked = [{"type": "text", "text": "Which number?"}, PICTURE]
    await collect(runtime(), [SeeingMessage(role="user", content=asked)])
    blocks = blocks_of(json.loads(record.read_text(encoding="utf-8"))["stdin"])
    assert blocks == [{"type": "text", "text": "Which number?"}, IMAGE_BLOCK]


def test_a_chat_without_a_picture_is_sent_as_before() -> None:
    talk = [
        SeeingMessage(role="user", content="one"),
        SeeingMessage(role="assistant", content="two"),
        SeeingMessage(role="user", content="three"),
    ]
    _, blocks = render_prompt(talk)
    assert [b["text"] for b in blocks[1:]] == [
        "\n<user>\none\n</user>",
        "\n<assistant>\ntwo\n</assistant>",
        "\n<user>\nthree\n</user>",
    ]


async def test_the_picture_comes_through_the_agents_door(record) -> None:
    app = create_app(FakeAdapter(), token=TOKEN, claude=runtime(), claude_owner=OWNER)
    body = {"model": "default", "messages": [m.model_dump() for m in seen_talk()]}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://agent") as http:
        headers = {AGENT_TOKEN_HEADER: TOKEN, OWNER_HEADER: OWNER}
        answer = await http.post("/claude/complete", headers=headers, json=body)
        assert answer.status_code == 200, answer.text
        body["messages"][-1]["content"][1]["data"] = "not a picture!"
        refused = await http.post("/claude/complete", headers=headers, json=body)
        assert refused.status_code == 422
    stdin = json.loads(record.read_text(encoding="utf-8"))["stdin"]
    assert IMAGE_BLOCK in blocks_of(stdin)
