"""Programs that are installed but closed, and what this computer's owner keeps
from Lycosa (Sprint 18, phases 3b and 3c). The programs are stand-ins."""

import json

import pytest

from lycosa_agent import settings_file
from lycosa_agent.config import AgentSettings
from lycosa_agent.runtimes import local
from lycosa_agent.runtimes.local import Limit
from lycosa_agent.runtimes.openai_compat import ServerError
from lycosa_agent.runtimes.registry import with_model_details
from tests.fake_model_server import FakeModelServer
from tests.test_local_servers import agent, by_name, searching

OLLAMA_MODEL = "llama3.2:1b"


def having(*programs: str, **options):
    """This computer, with these programs installed."""
    models = searching(**options)
    models._is_installed = lambda program: program in programs
    return models


# --- installed, but its server is off --------------------------------------------


async def test_an_installed_program_that_is_closed_is_named_with_the_next_step():
    models = having("lmstudio", "llamacpp")
    await models.refresh()
    found = by_name(models.runtimes())
    assert found.keys() == {"lmstudio", "llamacpp"}
    assert found["lmstudio"]["state"] == "not_started"
    assert found["lmstudio"]["message"] == (
        "LM Studio is installed, but its server isn't running. Run there: lms server start"
    )
    assert 'llama-server -m "model.gguf"' in found["llamacpp"]["message"]
    assert found["lmstudio"]["models"] == []
    assert models.health() == {"ollama": False}  # it says nothing about a closed program
    await models.aclose()


async def test_a_running_program_is_not_called_closed():
    with FakeModelServer("lmstudio") as server:
        models = having("lmstudio")
        models._places = [server.origin]
        await models.refresh()
        assert [(r["kind"], r["state"]) for r in models.runtimes()] == [("lmstudio", "ready")]
        await models.aclose()


async def test_a_program_installed_later_shows_by_itself(monkeypatch):
    monkeypatch.setattr(local, "SEARCH_SECONDS", 0)
    models = having()
    await models.refresh()
    assert not await models.check()
    models._is_installed = lambda program: program == "jan"
    assert await models.check()
    (jan,) = models.runtimes()
    assert jan["state"] == "not_started" and "Local API Server" in jan["message"]
    assert not await models.check()
    await models.aclose()


async def test_asking_a_computer_whose_programs_are_all_closed_names_them():
    models = having("lmstudio")
    async with agent(models) as client:
        answer = await client.get("/runtimes")
    assert answer.status_code == 503
    assert "LM Studio is installed" in answer.json()["detail"]["message"]
    await models.aclose()


def test_a_program_is_found_on_the_path_or_in_its_own_folder(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(local.Path, "home", lambda: tmp_path)
    assert not any(local.is_installed(p) for p in local._PROGRAMS)
    for folder, name in (("bin", "llama-server"), (".lmstudio/bin", "lms")):
        (tmp_path / folder).mkdir(parents=True)
        for file in (name, f"{name}.exe"):
            (tmp_path / folder / file).write_text("#!/bin/sh\n")
            (tmp_path / folder / file).chmod(0o755)
    assert [p for p in local._PROGRAMS if local.is_installed(p)] == ["lmstudio", "llamacpp"]


# --- the owner's limit ------------------------------------------------------------


async def test_only_the_allowed_model_is_reported_and_run():
    with FakeModelServer("lmstudio") as studio, FakeModelServer("ollama") as ollama:
        models = searching(studio.origin, ollama=ollama.origin)
        models.limit = Limit.of([], ["google/gemma-4"])
        async with agent(models) as client:
            found = by_name((await client.get("/runtimes")).json()["runtimes"])
            studio_id = next(k for k in found if k != "ollama")
            assert found[studio_id]["models"] == ["google/gemma-4"]
            assert [d["name"] for d in found[studio_id]["details"]] == ["google/gemma-4"]
            assert found["ollama"]["models"] == [] and found["ollama"]["details"] == []
            assert found["ollama"]["state"] == "not_allowed"
            assert (await client.get("/models")).json() == ["google/gemma-4"]

            async def run(**body):
                return (await client.post("/execute", json={"prompt": "hi", **body})).json()

            assert (await run(model="google/gemma-4"))["status"] == "succeeded"
            for refused in (
                {"model": "embed"},
                {"model": "embed", "runtime": studio_id},
                {"model": OLLAMA_MODEL},
                {"model": OLLAMA_MODEL, "runtime": "ollama"},
            ):
                answer = await run(**refused)
                assert answer["status"] == "failed", refused
                assert "owner doesn't let Lycosa use" in answer["error"]
        assert len(studio.chats) == 1 and ollama.chats == []
        assert "ollama" not in models.health()
        await models.aclose()


async def test_only_the_allowed_program_is_reported_and_run():
    with FakeModelServer("lmstudio") as studio, FakeModelServer("ollama") as ollama:
        models = searching(studio.origin, ollama=ollama.origin)
        models.limit = Limit.of(["ollama"], [])
        models._is_installed = lambda program: program == "jan"
        async with agent(models) as client:
            found = (await client.get("/runtimes")).json()["runtimes"]
            assert [r["name"] for r in found] == ["ollama"]  # nor Jan, which is closed
            body = {"model": "google/gemma-4", "prompt": "hi"}
            assert (await client.post("/execute", json=body)).json()["status"] == "failed"
            body["runtime"] = f"lmstudio-{studio.port}"
            assert (await client.post("/execute", json=body)).json()["status"] == "failed"
        assert studio.chats == []
        assert models.health() == {"ollama": True}
        await models.aclose()


async def test_a_kept_program_is_never_used_when_it_is_the_only_one():
    with FakeModelServer("ollama") as ollama:
        models = searching(ollama=ollama.origin)
        models.limit = Limit.of(["lmstudio"], [])
        await models.refresh()
        with pytest.raises(ServerError, match="owner doesn't let Lycosa"):
            await models.server_for(OLLAMA_MODEL)
        with pytest.raises(ServerError, match="owner doesn't let Lycosa"):
            await models.pull_model(OLLAMA_MODEL)
        assert models.runtimes() == []
        await models.aclose()


async def test_the_hardware_profile_doesnt_name_kept_models():
    with FakeModelServer("ollama") as ollama:
        models = searching(ollama=ollama.origin)
        probed = {
            "runtimes": [{"name": "ollama", "version": "1", "models": [OLLAMA_MODEL, "secret:7b"]}],
            "v2": {
                "gpus": [],
                "runtime": {
                    "ollama": {
                        "installed": True,
                        "models": [OLLAMA_MODEL, "secret:7b"],
                        "loaded": [{"name": "secret:7b", "vram_gb": 5.0}],
                    }
                },
            },
        }
        models.limit = Limit.of([], [OLLAMA_MODEL])
        profile = await with_model_details(probed, models)
        assert "secret" not in json.dumps(profile)
        assert profile["v2"]["runtime"]["ollama"]["models"] == [OLLAMA_MODEL]
        assert probed["v2"]["runtime"]["ollama"]["loaded"]  # the probe's own copy is kept
        models.limit = Limit.of(["jan"], [])
        assert OLLAMA_MODEL not in json.dumps(await with_model_details(probed, models))
        await models.aclose()


def test_a_name_without_a_tag_is_ollamas_latest():
    limit = Limit.of([], ["llama3.2", "qwen3:latest"])
    assert limit.model("llama3.2:latest") and limit.model("qwen3")
    assert not limit.model("llama3.2:1b")


def test_the_limit_is_saved_and_all_lifts_it(tmp_path, monkeypatch):
    from lycosa_agent.main import _parser, _settings

    monkeypatch.setenv("LYCOSA_SETTINGS_FILE", str(tmp_path / "settings.json"))

    def run(*flags: str) -> AgentSettings:
        settings, given = _settings(_parser().parse_args(["run", *flags]))
        settings_file.save(given)
        return settings

    run("--only-program", "ollama", "--only-model", "a:1b", "--only-model", "b")
    later = AgentSettings()  # after a restart
    assert (later.allowed_programs, later.allowed_models) == (["ollama"], ["a:1b", "b"])
    run("--name", "pc")  # other flags leave it alone
    assert AgentSettings().allowed_models == ["a:1b", "b"]
    run("--only-model", "all")
    later = AgentSettings()
    assert (later.allowed_programs, later.allowed_models) == (["ollama"], [])


def test_an_empty_name_is_refused_and_never_lifts_the_limit(run_cli, capsys):
    assert run_cli("check", "--only-model", " ") == 51
    assert "need a name" in capsys.readouterr().err


def test_the_owner_sees_everything_and_what_is_kept(run_cli, capsys):
    with FakeModelServer("lmstudio") as server:
        options = ("--local-server", server.origin, "--only-model")
        assert run_cli("models", *options, "google/gemma-4") == 0
        said = capsys.readouterr().out.splitlines()
        assert not any("gemma" in line and "you keep" in line for line in said)
        assert any("embed" in line and "you keep this one from Lycosa" in line for line in said)
        assert run_cli("models", *options, "other") == 1
        assert "Lycosa may use none of these models" in capsys.readouterr().out


def test_the_controller_is_told_that_there_is_a_limit():
    from lycosa_agent.main import _with_capabilities

    def told(**settings) -> bool:
        profile = _with_capabilities({}, AgentSettings(**settings))
        return profile["extra"]["agent_capabilities"]["models_limited"]

    assert not told()
    assert told(allowed_models=["a"]) and told(allowed_programs=["ollama"])
