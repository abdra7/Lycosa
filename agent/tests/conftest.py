import _thread
import os
import sys
import threading

import pytest

PROFILE = {"cpu_model": "x", "cpu_cores": 1, "ram_gb": 1.0, "storage_gb": 1.0}


@pytest.fixture(autouse=True)
def _no_saved_settings(monkeypatch):
    """Tests never read or write the settings of the person running them."""
    for name in list(os.environ):
        if name.startswith("LYCOSA_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("LYCOSA_SETTINGS_FILE", "none")


@pytest.fixture
def quick_agent(monkeypatch, tmp_path):
    """The real agent without hardware probes, mDNS, a runtime or long waits."""
    from lycosa_agent import main
    from lycosa_agent.runtimes.ollama import OllamaAdapter

    async def no_runtime(self):
        raise ConnectionError("no runtime in this test")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("LYCOSA_SETTINGS_FILE", str(tmp_path / "settings.json"))
    monkeypatch.setenv("LYCOSA_DISCOVERY_ENABLED", "false")
    monkeypatch.setenv("LYCOSA_EXEC_HOST", "127.0.0.1")
    monkeypatch.setenv("LYCOSA_EXEC_PORT", "0")
    monkeypatch.setattr(main, "collect_profile", lambda *a, **k: dict(PROFILE, extra={}))
    monkeypatch.setattr(main, "_MIN_HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(main, "_RETRY_SECONDS", [0.05])
    monkeypatch.setenv("LYCOSA_FIND_LOCAL_SERVERS", "false")
    monkeypatch.setattr(OllamaAdapter, "list_models", no_runtime)
    monkeypatch.setattr(OllamaAdapter, "describe", no_runtime)


@pytest.fixture
def run_cli(monkeypatch):
    """Run `lycosa-agent …` in this process; its exit code. Fails the test when
    the command doesn't end by itself."""
    from lycosa_agent import main

    def run(*argv: str, seconds: float = 8) -> int:
        monkeypatch.setattr(sys, "argv", ["lycosa-agent", *argv])
        expired = threading.Event()

        def stop() -> None:
            expired.set()
            _thread.interrupt_main()

        timer = threading.Timer(seconds, stop)
        timer.start()
        code = 0
        try:
            main.cli()
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
        finally:
            timer.cancel()
        if expired.is_set():
            pytest.fail(f"lycosa-agent was still running after {seconds} s")
        return code

    return run
