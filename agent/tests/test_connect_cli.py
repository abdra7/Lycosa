"""What a person sees when they run `lycosa-agent`: every setup mistake ends
with one clear reason, never a traceback (Sprint 18).

The real command line runs against real sockets.
"""

import socket

import pytest

from tests.fake_controller import GOOD_KEY, FakeController

pytestmark = pytest.mark.usefixtures("quick_agent")


def test_wrong_key_is_one_message_not_a_traceback(run_cli, capsys):
    with FakeController(key="lyc_ffffffff_" + "B" * 43) as controller:
        code = run_cli("run", "--controller-url", controller.url, "--api-key", GOOD_KEY)
    err = capsys.readouterr().err
    assert code == 20
    assert "[bad_key]" in err and "Traceback" not in err
    assert GOOD_KEY not in err


def test_damaged_key_is_named_before_anything_is_sent(run_cli, capsys):
    damaged = GOOD_KEY.replace("lyc_", "lyc", 1)[:-1]  # as chat apps do: 54 characters
    with FakeController() as controller:
        code = run_cli("run", "--controller-url", controller.url, "--api-key", damaged)
        assert controller.requests == []
    err = capsys.readouterr().err
    assert code == 21
    assert "54" in err and "56" in err and damaged not in err


def test_a_taken_port_is_reported_before_registering(run_cli, monkeypatch, capsys):
    with socket.socket() as taken, FakeController() as controller:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = str(taken.getsockname()[1])
        monkeypatch.setenv("LYCOSA_EXEC_PORT", port)
        code = run_cli("run", "--controller-url", controller.url, "--api-key", GOOD_KEY)
        assert controller.registrations == [], "registered a node that can't receive tasks"
    assert code == 50
    assert port in capsys.readouterr().err


def test_the_agent_port_answers_when_the_controller_hears_of_it(run_cli):
    seen = {}

    def try_back(body):
        host, port = body["agent_url"].removeprefix("http://").split(":")
        with socket.socket() as probe:
            probe.settimeout(2)
            seen["back"] = probe.connect_ex(("127.0.0.1", int(port)))

    with FakeController() as controller:
        controller.on_register = try_back
        controller.after = (1, 409, "conflict", "API key is not bound to a node; register first")
        run_cli("run", "--controller-url", controller.url, "--api-key", GOOD_KEY)
    assert seen["back"] == 0


def test_a_removed_computer_stops_and_does_not_come_back(run_cli, capsys):
    with FakeController() as controller:
        controller.after = (2, 409, "conflict", "API key is not bound to a node; register first")
        code = run_cli("run", "--controller-url", controller.url, "--api-key", GOOD_KEY)
        assert len(controller.registrations) == 1
    assert code == 40
    assert "removed from Lycosa" in capsys.readouterr().err


def test_a_revoked_key_stops_the_agent(run_cli, capsys):
    with FakeController() as controller:
        controller.after = (1, 401, "unauthorized", "Invalid API key")
        code = run_cli("run", "--controller-url", controller.url, "--api-key", GOOD_KEY)
    assert code == 20
    assert "revoked" in capsys.readouterr().err
