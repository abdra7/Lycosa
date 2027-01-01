"""Every program that runs models on this computer, not only Ollama (Sprint 18,
phase 3a). The programs are stand-ins that answer as documented."""

import json
import socket
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient

from lycosa_agent import settings_file
from lycosa_agent.config import AgentSettings
from lycosa_agent.executor import AGENT_TOKEN_HEADER, create_app
from lycosa_agent.runtimes import local
from lycosa_agent.runtimes.identify import UNKNOWN, identify
from lycosa_agent.runtimes.local import LocalModels, LocalServerSetting, build, ollama_address
from lycosa_agent.runtimes.registry import with_model_details
from tests.fake_model_server import PROGRAMS, FakeModelServer

TOKEN = "s3cret-agent-token-of-decent-length"
HEADERS = {AGENT_TOKEN_HEADER: TOKEN}
KEY = "sk-local-secret-0123456789"


def closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def nothing() -> str:
    return f"http://localhost:{closed_port()}"


def searching(*origins: str, ollama: str = "", chosen: list[Any] | None = None) -> LocalModels:
    """This computer, with known programs expected at `origins`."""
    models = build(ollama or nothing(), chosen, search=False)
    models._places = list(origins)
    return models


def agent(models: LocalModels) -> AsyncClient:
    app = create_app(models, token=TOKEN)
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://agent", headers=HEADERS)


def by_name(runtimes: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["name"]: r for r in runtimes}


# --- which program is it ------------------------------------------------------


@pytest.mark.parametrize("program", [p for p in PROGRAMS if p not in ("stranger", "lycosa")])
async def test_a_program_is_known_by_its_reply(program):
    with FakeModelServer(program) as server:
        assert await identify(server.origin) == (program, False)


@pytest.mark.parametrize("program", ["llamacpp", "vllm", "localai", "jan", "litellm"])
async def test_a_program_behind_a_key_is_still_known(program):
    with FakeModelServer(program, key=KEY) as server:
        assert await identify(server.origin) == (program, True)


async def test_what_is_not_a_model_program_is_left_alone():
    with FakeModelServer("lycosa") as controller:  # vLLM's port is the controller's too
        assert await identify(controller.origin) is None
    with FakeModelServer("stranger") as server:
        assert await identify(server.origin) == (UNKNOWN, False)
    with pytest.raises(httpx.ConnectError):
        await identify(nothing())


async def test_a_reply_without_an_end_is_not_read_to_the_end():
    with FakeModelServer("stranger") as server:
        server.private["/v1/models"] = b"x" * (5 * 1024 * 1024)
        assert await identify(server.origin) is None


# --- finding and listing them -------------------------------------------------


@pytest.mark.parametrize("program", ["llamacpp", "vllm", "sglang", "lmstudio", "localai", "jan"])
async def test_a_known_program_is_found_and_used_without_any_setting(program):
    with FakeModelServer(program) as server:
        models = searching(server.origin)
        async with agent(models) as client:
            found = (await client.get("/runtimes")).json()["runtimes"]
            assert [(r["kind"], r["state"]) for r in found] == [(program, "ready")]
            runtime, name = found[0]["name"], found[0]["models"][0]
            answer = await client.post(
                "/execute", json={"runtime": runtime, "model": name, "prompt": "hi"}
            )
            assert answer.json() == {
                "status": "succeeded",
                "output": f"{program}: hi",
                "error": None,
                "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
                "reasoning": None,
            }
        assert server.chats[0]["model"] == name and server.chats[0]["stream"] is False
        assert {sent for _, _, sent in server.requests} == {None}  # nobody was sent a key
        await models.aclose()


async def test_each_program_says_what_it_knows_and_the_rest_stays_unknown():
    async def details(program: str) -> list[dict[str, Any]]:
        with FakeModelServer(program) as server:
            models = searching(server.origin)
            await models.refresh()
            await models.aclose()
            return models.runtimes()[0]["details"]

    gemma, embed = await details("lmstudio")
    assert gemma["capabilities"] == ["completion", "tools", "vision", "thinking"]
    assert (gemma["size_bytes"], gemma["parameters"]) == (17990911801, "26B-A4B")
    assert (gemma["quantization"], gemma["context_length"]) == ("Q4_K_M", 262144)
    assert embed["capabilities"] == ["embedding"]

    (llama,) = await details("llamacpp")
    assert (llama["parameters"], llama["quantization"]) == ("8.0B", "Q4_K_M")
    assert llama["context_length"] == 8192
    assert llama["capabilities"] is None  # its list doesn't say

    (vllm,) = await details("vllm")
    assert vllm["context_length"] == 40960
    assert vllm["capabilities"] is None and vllm["size_bytes"] is None

    phi, whisper = await details("localai")
    assert phi["capabilities"] == ["completion", "tools"] and phi["context_length"] == 4096
    assert whisper["capabilities"] == ["transcript"]

    own, cloud = await details("jan")
    assert not own["remote"] and cloud["remote"]


async def test_a_model_that_only_decides_cant_chat():
    with FakeModelServer("llamacpp") as server:
        entry = server.private["/v1/models"]["data"][0]
        server.private["/v1/models"] = {
            "data": [{**entry, "architecture": {"output_modalities": ["decisions"]}}]
        }
        models = searching(server.origin)
        await models.refresh()
        assert models.runtimes()[0]["details"][0]["capabilities"] == ["decisions"]
        await models.aclose()


async def test_an_lm_studio_from_before_its_own_list_still_works():
    with FakeModelServer("lmstudio") as server:
        del server.private["/api/v1/models"]
        server.private["/api/v0/models"] = {
            "data": [{"id": "google/gemma-4", "type": "llm", "state": "loaded"}]
        }
        assert await identify(server.origin) == ("lmstudio", False)
        models = searching(server.origin)
        await models.refresh()
        assert models.runtimes()[0]["models"] == ["google/gemma-4", "embed"]
        await models.aclose()


@pytest.mark.parametrize("program", ["litellm", "clawrouter", "stranger"])
async def test_a_program_that_may_send_prompts_away_waits_for_a_yes(program):
    with FakeModelServer(program) as server:
        models = searching(server.origin)
        await models.refresh()
        (found,) = models.runtimes()
        assert (found["state"], found["models"]) == ("not_allowed", [])
        assert f"--local-server {server.origin}/v1" in found["message"]
        assert found["name"] not in models.health()
        async with agent(models) as client:
            refused = await client.post(
                "/execute", json={"runtime": found["name"], "model": "gpt-6", "prompt": "hi"}
            )
        assert refused.json()["status"] == "failed" and "--local-server" in refused.json()["error"]
        assert server.chats == []
        await models.aclose()

        # the owner's yes is the address; the models still don't count as local
        chosen = searching(chosen=[LocalServerSetting(url=server.origin)])
        await chosen.refresh()
        (allowed,) = chosen.runtimes()
        assert allowed["state"] == "ready"
        assert all(d["remote"] for d in allowed["details"]) is (program != "stranger")
        await chosen.aclose()


async def test_a_forgotten_stranger_leaves_the_list_when_it_stops():
    with FakeModelServer("litellm") as server:
        models = searching(server.origin)
        assert await models.look() is True
        assert await models.look() is False  # still there: nothing new to tell
    assert await models.look() is True
    assert models.runtimes() == []
    await models.aclose()


# --- several at once ----------------------------------------------------------


async def test_two_programs_with_a_model_of_the_same_name():
    with FakeModelServer("vllm") as one, FakeModelServer("sglang") as two:
        for server in (one, two):
            server.private["/v1/models"]["data"][0]["id"] = "same"
        try:
            models = searching(one.origin, two.origin)
            async with agent(models) as client:
                found = by_name((await client.get("/runtimes")).json()["runtimes"])
                assert {n: r["models"] for n, r in found.items()} == dict.fromkeys(found, ["same"])
                for name, runtime in found.items():
                    body = {"runtime": name, "model": "same", "prompt": "who"}
                    answer = (await client.post("/execute", json=body)).json()
                    assert answer["output"] == f"{runtime['kind']}: who"
        finally:
            await models.aclose()
            for server in (one, two):  # the lists are shared by the tests
                server.private["/v1/models"]["data"][0]["id"] = server.program


async def notices_the_stop(models: LocalModels) -> bool:
    """Windows takes two seconds to say that nothing listens at an address, so
    the first look can end before that, and only the second one counts."""
    return await models.check() or await models.check()


async def test_one_stopped_program_doesnt_hide_the_models_of_another():
    with FakeModelServer("lmstudio") as stays:
        with FakeModelServer("llamacpp") as stops:
            models = searching(stays.origin, stops.origin)
            await models.refresh()
            assert await models.check() is False
            assert set(models.health().values()) == {True}
        assert await notices_the_stop(models) is True
        found = by_name(models.runtimes())
        stopped = found[f"llamacpp-{stops.port}"]
        assert stopped["state"] == "not_answering" and stopped["models"] == ["qwen3-8b"]
        assert "llama.cpp isn't answering" in stopped["message"]
        assert models.health() == {f"lmstudio-{stays.port}": True, stopped["name"]: False}
        async with agent(models) as client:
            assert (await client.get("/models")).json() == ["google/gemma-4", "embed"]
            body = {"runtime": stopped["name"], "model": "qwen3-8b", "prompt": "hi"}
            answer = (await client.post("/execute", json=body)).json()
            assert answer["status"] == "failed" and "isn't answering" in answer["error"]

        # it comes back by itself, and the controller hears of it
        with FakeModelServer("llamacpp", port=stops.port):
            assert await models.check() is True
            assert by_name(models.runtimes())[stopped["name"]]["state"] == "ready"
        await models.aclose()


async def test_another_program_at_the_same_address_is_not_taken_for_the_first():
    with FakeModelServer("llamacpp") as first:
        models = searching(first.origin)
        await models.refresh()
    await models.check()
    with FakeModelServer("localai", port=first.port):
        assert await models.check() is True
        assert [(r["kind"], r["models"]) for r in models.runtimes()] == [
            ("localai", ["phi-4", "whisper-1"])
        ]
    await models.aclose()


async def test_nor_when_the_first_one_was_only_late():
    """One look without an answer isn't "stopped" yet, but it can have been."""
    with FakeModelServer("llamacpp") as first:
        models = searching(first.origin)
        await models.refresh()
    with socket.create_server(("127.0.0.1", first.port)):  # takes the call, says nothing
        assert await models.check(0.2) is False
    with FakeModelServer("localai", port=first.port):
        assert await models.check() is True
        assert [(r["kind"], r["models"]) for r in models.runtimes()] == [
            ("localai", ["phi-4", "whisper-1"])
        ]
    await models.aclose()


async def test_a_late_program_stays_when_it_cant_say_who_it_is(monkeypatch):
    async def says_nothing(origin):
        return None

    with FakeModelServer("llamacpp") as server:
        models = searching(server.origin)
        await models.refresh()
        models.servers[-1].late = 1
        monkeypatch.setattr(local, "identify", says_nothing)
        await models.check()
        assert by_name(models.runtimes())[f"llamacpp-{server.port}"]["state"] == "ready"
    await models.aclose()


async def test_a_program_started_later_is_found(monkeypatch):
    port = closed_port()
    models = searching(f"http://localhost:{port}")
    await models.refresh()
    assert models.runtimes() == []
    with FakeModelServer("vllm", port=port):
        assert await models.check() is False  # not looked for again yet
        monkeypatch.setattr(local, "SEARCH_SECONDS", 0)
        assert await models.check() is True
        assert models.runtimes()[0]["kind"] == "vllm"
    await models.aclose()


async def test_a_new_model_is_noticed():
    with FakeModelServer("ollama") as server:
        server.public["/api/tags"] = {"models": [{"name": "a:1b"}]}
        models = searching(ollama=server.origin)
        await models.refresh()
        assert await models.check() is False
        server.public["/api/tags"] = {"models": [{"name": "a:1b"}, {"name": "b:1b"}]}
        assert await models.check() is True
        assert models.runtimes()[0]["models"] == ["a:1b", "b:1b"]
        server.public["/api/tags"] = {"models": []}
        await models.check()
        assert models.runtimes()[0]["state"] == "no_models"
    await models.aclose()


async def test_a_busy_program_isnt_called_stopped_after_one_slow_answer(monkeypatch):
    with FakeModelServer("vllm") as server:
        models = searching(server.origin)
        await models.refresh()
        found = models.servers[1]

        async def slow() -> list[str]:
            raise TimeoutError

        monkeypatch.setattr(found.adapter, "list_models", slow)
        assert await models.check() is False and found.answering
        assert await models.check() is True and not found.answering
        await models.aclose()


# --- a computer without Ollama, and controllers that know only Ollama ---------


async def test_a_computer_without_ollama_isnt_reported_as_broken():
    with FakeModelServer("lmstudio") as server:
        models = searching(server.origin)
        profile = await with_model_details({"cpu_cores": 1, "runtimes": []}, models)
        assert [r["kind"] for r in profile["runtimes"]] == ["lmstudio"]
        assert "ollama" not in models.health()
        await models.aclose()
    empty = searching()
    await empty.refresh()
    assert empty.health() == {"ollama": False}  # nothing at all runs here
    await empty.aclose()


async def test_an_installed_but_closed_ollama_is_named():
    models = searching()
    probed = {"runtimes": [{"name": "ollama", "version": None, "models": []}]}
    (found,) = (await with_model_details(probed, models))["runtimes"]
    assert found["state"] == "not_answering" and "Ollama isn't answering" in found["message"]
    await models.aclose()


async def test_an_older_controller_names_only_the_model():
    with FakeModelServer("ollama") as ollama, FakeModelServer("jan") as jan:
        models = searching(jan.origin, ollama=ollama.origin)
        async with agent(models) as client:
            # /models is all it knows
            assert "jan-v3" in (await client.get("/models")).json() or await models.look()
            body = {"provider": "ollama", "model": "jan-v3", "prompt": "hi"}
            assert (await client.post("/execute", json=body)).json()["output"] == "jan: hi"
            # it can't know that this one would leave the computer
            body["model"] = "gpt-6"
            refused = (await client.post("/execute", json=body)).json()
            assert refused["status"] == "failed" and len(jan.chats) == 1
        await models.aclose()


# --- addresses and keys from the owner ----------------------------------------


async def test_ollamas_openai_address_works_as_any_other_program():
    """Test 9 of the sprint: the path that isn't Ollama's, with nothing new to
    install."""
    with FakeModelServer("ollama") as server:
        chosen = [LocalServerSetting(url=f"{server.origin}/v1")]
        models = searching(ollama=server.origin, chosen=chosen)
        async with agent(models) as client:
            found = by_name((await client.get("/runtimes")).json()["runtimes"])
            custom = f"custom-localhost-{server.port}"
            assert set(found) == {"ollama", custom}
            assert found[custom]["label"] == f"Ollama (localhost:{server.port})"
            assert found["ollama"]["models"] == found[custom]["models"] == ["llama3.2:1b"]
            assert not found[custom]["details"][0]["remote"]
            body = {"runtime": custom, "model": "llama3.2:1b", "prompt": "hi"}
            assert (await client.post("/execute", json=body)).json()["output"] == "ollama: hi"
        assert ("POST", "/v1/chat/completions", None) in server.requests
        await models.aclose()


async def test_a_program_that_asks_for_a_key_says_how_to_give_it():
    with FakeModelServer("llamacpp", key=KEY) as server:
        models = searching(server.origin)
        await models.refresh()
        (found,) = models.runtimes()
        assert found["state"] == "needs_key"
        assert f"--local-server {server.origin}/v1 YOUR-KEY" in found["message"]
        await models.aclose()

        chosen = searching(chosen=[LocalServerSetting(url=server.origin, key=f" {KEY}\n")])
        await chosen.refresh()
        (found,) = chosen.runtimes()
        assert (found["kind"], found["state"]) == ("llamacpp", "ready")
        assert found["label"] == f"llama.cpp (localhost:{server.port})"
        assert KEY not in json.dumps(found)
        await chosen.aclose()

        wrong = searching(chosen=[LocalServerSetting(url=server.origin, key="sk-wrong")])
        await wrong.refresh()
        (found,) = wrong.runtimes()
        assert found["state"] == "wrong_key" and "sk-wrong" not in json.dumps(found)
        await wrong.aclose()


async def test_an_error_never_repeats_the_key():
    with FakeModelServer("llamacpp", key=KEY) as server:
        models = searching(chosen=[LocalServerSetting(url=server.origin, key=KEY)])
        await models.refresh()
        name = models.runtimes()[0]["name"]
        body = {"runtime": name, "model": "qwen3-8b", "prompt": "hi"}
        async with agent(models) as client:
            server.chat = (400, {"error": {"message": f"bad request with {KEY}"}})
            error = (await client.post("/execute", json=body)).json()["error"]
            assert "bad request with [key]" in error and "(400)" in error
            server.chat = (200, {"choices": []})
            error = (await client.post("/execute", json=body)).json()["error"]
            assert "Lycosa can't read" in error
        await models.aclose()


async def test_a_program_without_counts_reports_none():
    with FakeModelServer("sglang") as server:
        server.usage = None
        models = searching(server.origin)
        await models.refresh()
        body = {"model": server.private["/v1/models"]["data"][0]["id"], "prompt": "hi"}
        async with agent(models) as client:
            assert (await client.post("/execute", json=body)).json()["usage"] == {}
        await models.aclose()


async def test_what_a_model_thought_comes_with_its_answer():
    with FakeModelServer("vllm") as server:
        models = searching(server.origin)
        await models.refresh()
        body = {"model": server.private["/v1/models"]["data"][0]["id"], "prompt": "hi"}
        async with agent(models) as client:
            assert (await client.post("/execute", json=body)).json()["reasoning"] is None
            said = {"content": "4", "reasoning_content": "2 and 2"}
            server.chat = (200, {"choices": [{"message": said}]})
            answer = (await client.post("/execute", json=body)).json()
            assert (answer["output"], answer["reasoning"]) == ("4", "2 and 2")
        await models.aclose()


async def test_only_options_with_the_same_meaning_are_passed_on():
    with FakeModelServer("vllm") as server:
        models = searching(server.origin)
        await models.refresh()
        found = models.servers[1]
        options = {"temperature": 0, "num_predict": 50, "num_ctx": 4096, "seed": 7}
        await found.adapter.generate_with_usage("m", "hi", options)
        sent = server.chats[0]
        assert (sent["temperature"], sent["max_tokens"], sent["seed"]) == (0, 50, 7)
        assert "num_ctx" not in sent and "num_predict" not in sent
        await found.adapter.generate_with_usage("m", "hi", {"num_predict": -1})  # no limit
        assert "max_tokens" not in server.chats[1]
        await models.aclose()


@pytest.mark.parametrize(
    ("given", "used"),
    [
        ("localhost:1234", "http://localhost:1234/v1"),
        (" http://127.0.0.1:1234/ ", "http://127.0.0.1:1234/v1"),
        ("http://localhost:1234/v1/chat/completions", "http://localhost:1234/v1"),
        ("http://localhost:1234/v1/models", "http://localhost:1234/v1"),
        ("https://gpu.lan/api/openai/", "https://gpu.lan/api/openai"),
        ("http://[::1]:9000", "http://[::1]:9000/v1"),
    ],
)
def test_an_address_can_be_written_in_the_usual_ways(given, used):
    assert LocalServerSetting(url=given).url == used


@pytest.mark.parametrize(
    "wrong",
    ["ftp://x", "http://", "http://me:pw@localhost:1", "http://localhost:99999", "http://x?k=1"],
)
def test_an_address_that_cant_work_is_refused(wrong):
    with pytest.raises(ValueError):
        LocalServerSetting(url=wrong)


async def test_a_program_on_another_computer_isnt_local():
    models = build("http://localhost:1", [LocalServerSetting(url="http://10.1.2.3:1234")])
    assert models.servers[1].id == "custom-10.1.2.3-1234"
    assert models.servers[1].adapter.remote is True
    here = build("http://localhost:1", [LocalServerSetting(url="http://host.docker.internal:1234")])
    assert here.servers[1].adapter.remote is False
    await models.aclose()
    await here.aclose()


# --- lycosa-agent models --------------------------------------------------------


def test_the_owner_can_list_the_models(run_cli, capsys):
    with FakeModelServer("lmstudio", key=KEY) as server:
        assert run_cli("models", "--local-server", server.origin, KEY) == 0
    said = capsys.readouterr().out
    assert f"LM Studio (localhost:{server.port})  [custom-localhost-{server.port}]" in said
    assert "google/gemma-4  (18.0 GB, chat, tools, vision, reasoning)" in said
    assert "embed  (0.1 GB, embedding)" in said
    assert KEY not in said


async def test_without_a_program_it_says_how_to_run_a_model_file():
    models = searching()
    await models.refresh()
    text, ready = local.report(models, lambda program: None)
    assert not ready
    assert "Install one, for example Ollama, LM Studio or llama.cpp." in text
    assert 'llama-server -m "model.gguf"' in text and "ollama create" in text
    text, _ = local.report(models, lambda p: "/bin/x" if p == "llama-server" else None)
    assert "llama.cpp is installed. Start it, then try again." in text
    assert "ollama create" not in text  # only what this computer has
    await models.aclose()


# --- settings -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "used"),
    [
        (None, "http://localhost:11434"),
        ("", "http://localhost:11434"),
        ("0.0.0.0", "http://127.0.0.1:11434"),
        ("0.0.0.0:11500", "http://127.0.0.1:11500"),
        (":11500", "http://127.0.0.1:11500"),
        ("192.168.1.9", "http://192.168.1.9:11434"),
        ("http://192.168.1.9", "http://192.168.1.9:80"),
        ("https://ollama.lan/", "https://ollama.lan:443"),
        ("[::]:11500", "http://[::1]:11500"),
        ("::1", "http://[::1]:11434"),
        ("localhost:abc", "http://localhost:11434"),
    ],
)
def test_ollama_host_is_read_as_ollama_reads_it(value, used):
    assert ollama_address(value) == used


def test_ollama_host_counts_only_without_an_address(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "0.0.0.0:11500")
    assert AgentSettings().ollama_url == "http://127.0.0.1:11500"
    monkeypatch.setenv("LYCOSA_OLLAMA_URL", "http://localhost:7000")
    assert AgentSettings().ollama_url == "http://localhost:7000"


def test_the_flag_is_saved_and_the_key_never_shown(tmp_path, monkeypatch, capsys):
    from lycosa_agent.main import _parser, _settings

    monkeypatch.setenv("LYCOSA_SETTINGS_FILE", str(tmp_path / "settings.json"))
    args = ["run", "--local-server", "localhost:1234", KEY, "--local-server", "localhost:9000/v1"]
    settings, given = _settings(_parser().parse_args(args))
    assert [(s.url, s.key) for s in settings.local_servers] == [
        ("http://localhost:1234/v1", KEY),
        ("http://localhost:9000/v1", ""),
    ]
    assert KEY not in repr(settings.local_servers)
    settings_file.save(given)
    assert [s.key for s in AgentSettings().local_servers] == [KEY, ""]  # after a restart
    shown = settings_file.describe()
    assert "localhost:1234" in shown and KEY not in shown


@pytest.mark.parametrize("args", [["a", "b", "c"], ["http://localhost:1", "ключ"], ["ftp://x"]])
def test_a_wrong_local_server_is_one_clear_message(run_cli, capsys, args):
    assert run_cli("check", "--local-server", *args) == 51
    said = capsys.readouterr().err
    assert "Traceback" not in said and KEY not in said
