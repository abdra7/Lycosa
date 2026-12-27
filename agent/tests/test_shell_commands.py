"""Terminal commands like Claude Code's Bash tool (ADR-049): a real shell, a
working directory that persists but stays inside the workspace, a clean
environment, timeouts with process-tree kill, bounded output, background
commands, cancel, and the controller's signature for every command."""

import os
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from lycosa_agent.executor import create_app
from lycosa_agent.workspace.shell import MAX_OUTPUT_CHARS, clean_environment
from lycosa_agent.workspace.tools import TOOLS, ToolRunner, sign_approval

TOKEN = "agent-token-for-tests-0123456789"
pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell in CI")


@pytest.fixture
def root(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "notes.txt").write_text("one\ntwo\n")
    return ws


@pytest.fixture
def runner(root, tmp_path):
    runner = ToolRunner([str(root)], TOKEN, tmp_path / "checkpoints", commands=True)
    yield runner
    runner.shutdown()


def run(runner, root, tool="run_command", approve=True, call_id=None, **arguments):
    call_id = call_id or f"c-{time.monotonic_ns()}"
    approval = None
    if approve:
        expires = int(time.time()) + 300
        approval = {
            "signature": sign_approval(
                TOKEN,
                call_id=call_id,
                tool=tool,
                arguments=arguments,
                workspace=str(root.resolve()),
                expires_at=expires,
            ),
            "expires_at": expires,
        }
    return runner.run(
        call_id=call_id,
        tool=tool,
        arguments=arguments,
        workspace=str(root.resolve()),
        approval=approval,
    )


def test_a_real_shell_with_pipes_and_redirects(runner, root):
    result = run(runner, root, command="printf 'a\\nb\\nc\\n' | wc -l > count.txt && cat count.txt")
    assert result.status == "succeeded", result.error
    assert result.result["exit_code"] == 0
    assert result.result["output"].strip() == "3"
    assert (root / "count.txt").read_text().strip() == "3"
    assert result.result["shell"] in ("bash", "sh")


def test_a_failing_command_reports_its_exit_code_and_output(runner, root):
    result = run(runner, root, command="echo oops >&2; exit 3")
    assert result.status == "succeeded"
    assert result.result["exit_code"] == 3 and "oops" in result.result["output"]


def test_the_working_directory_persists_inside_the_workspace(runner, root):
    moved = run(runner, root, command="mkdir -p sub/deeper && cd sub/deeper", cwd=".")
    assert moved.result["cwd"] == "sub/deeper" and not moved.result["cwd_reset"]
    here = run(runner, root, command="pwd", cwd="sub/deeper")
    assert Path(here.result["output"].strip()).resolve() == (root / "sub" / "deeper").resolve()


@pytest.mark.parametrize("escape", ["cd /", "cd ..", "cd ~"])
def test_leaving_the_workspace_resets_to_its_root(runner, root, escape):
    result = run(runner, root, command=escape)
    assert result.result["cwd"] == "." and result.result["cwd_reset"] is True


@pytest.mark.parametrize("cwd", ["..", "/", "../ws2", "missing/dir"])
def test_a_start_folder_outside_the_workspace_is_never_used(runner, root, cwd):
    result = run(runner, root, command="pwd", cwd=cwd)
    assert result.status == "succeeded"
    assert Path(result.result["output"].strip()).resolve() == root.resolve()
    assert result.result["cwd_reset"] is True


def test_the_environment_carries_no_secrets(runner, root, monkeypatch):
    monkeypatch.setenv("LYCOSA_API_KEY", "lyc-secret-1")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-secret-2")
    monkeypatch.setenv("GITHUB_TOKEN", "ghp-secret-3")
    monkeypatch.setenv("MY_PASSWORD", "hunter2")
    output = run(runner, root, command="env").result["output"]
    for secret in ("lyc-secret-1", "sk-secret-2", "ghp-secret-3", "hunter2"):
        assert secret not in output
    assert "PATH=" in output
    env = clean_environment()
    assert not any(k.startswith("LYCOSA_") for k in env)


def test_stdin_is_closed(runner, root):
    started = time.monotonic()
    result = run(runner, root, command="cat", timeout=5000)
    assert result.result["exit_code"] == 0 and time.monotonic() - started < 4


def test_a_timeout_kills_the_whole_process_tree(runner, root):
    result = run(
        runner,
        root,
        command="sh -c 'echo $$ > child.pid; sleep 30' & sleep 30",
        timeout=1500,
    )
    assert result.result["timed_out"] is True
    pid = int((root / "child.pid").read_text())
    time.sleep(0.3)
    assert not _alive(pid)


def _alive(pid: int) -> bool:
    """Running, as opposed to gone or a zombie (killed but not yet reaped,
    which happens to orphans in containers whose init does not reap)."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    status = Path(f"/proc/{pid}/status")
    if status.exists():
        return "\nState:\tZ" not in status.read_text()
    return True


def test_output_is_bounded_and_keeps_the_end(runner, root):
    result = run(runner, root, command="seq 1 100000")
    output = result.result["output"]
    assert result.result["truncated"] is True and len(output) <= MAX_OUTPUT_CHARS
    assert output.rstrip().endswith("100000")


def test_timeouts_are_clamped(runner, root):
    result = run(runner, root, command="echo ok", timeout=10**9)
    assert result.status == "succeeded" and result.result["timeout_ms"] == 600_000


def test_every_command_needs_the_controllers_signature_once(runner, root):
    unsigned = run(runner, root, approve=False, command="touch nope.txt")
    assert unsigned.status == "denied" and not (root / "nope.txt").exists()
    signed = run(runner, root, call_id="once", command="touch yes.txt")
    assert signed.status == "succeeded" and (root / "yes.txt").exists()
    replay = run(runner, root, call_id="once", command="touch yes.txt")
    assert replay.status == "denied"
    changed = run(runner, root, call_id="other", approve=False, command="rm -rf .")
    assert changed.status == "denied"


def test_a_foreground_command_can_be_cancelled(runner, root):
    box = {}
    worker = threading.Thread(
        target=lambda: box.update(r=run(runner, root, call_id="long", command="sleep 30"))
    )
    started = time.monotonic()
    worker.start()
    for _ in range(50):
        if runner.cancel("long"):
            break
        time.sleep(0.05)
    worker.join(10)
    assert box["r"].result["cancelled"] is True and time.monotonic() - started < 8


def test_background_commands_run_report_and_stop(runner, root):
    started = run(
        runner,
        root,
        command="for i in 1 2 3; do echo line$i; sleep 0.1; done",
        run_in_background=True,
    )
    task = started.result["task_id"]
    assert started.result["status"] == "running"
    seen = ""
    for _ in range(50):
        first = run(runner, root, tool="read_command_output", approve=False, task_id=task)
        seen += first.result["output"]  # each read returns only what is new
        if first.result["status"] != "running":
            break
        time.sleep(0.1)
    assert first.result["status"] == "exited" and first.result["exit_code"] == 0
    assert seen == "line1\nline2\nline3\n"
    again = run(runner, root, tool="read_command_output", approve=False, task_id=task)
    assert again.result["output"] == ""

    server = run(runner, root, command="sleep 30", run_in_background=True)
    stopped = run(
        runner, root, tool="stop_command", approve=False, task_id=server.result["task_id"]
    )
    assert stopped.result["status"] == "killed"
    listed = runner.background_tasks(str(root.resolve()))
    assert {t["task_id"] for t in listed} >= {task, server.result["task_id"]}


def test_a_python_program_in_the_background_shows_each_line_at_once(runner, root):
    (root / "job.py").write_text("import time\nprint('step 1')\ntime.sleep(30)\nprint('step 2')\n")
    command = f"'{sys.executable}' job.py"
    started = run(runner, root, command=command, run_in_background=True)
    task_id = started.result["task_id"]
    output, deadline = "", time.time() + 10
    while "step 1" not in output and time.time() < deadline:
        time.sleep(0.2)
        read = run(runner, root, "read_command_output", approve=False, task_id=task_id)
        output += read.result["output"]
        assert read.result["status"] == "running"
    run(runner, root, "stop_command", approve=False, task_id=task_id)
    assert "step 1" in output and "step 2" not in output


def test_unknown_background_tasks_are_refused(runner, root):
    result = run(runner, root, tool="read_command_output", approve=False, task_id="bg-000000000000")
    assert result.status == "failed" and result.error_code == "not_found"


def test_commands_are_off_unless_the_owner_enables_them(root, tmp_path):
    off = ToolRunner([str(root)], TOKEN, tmp_path / "cp")
    assert "run_command" not in {t["id"] for t in off.tool_defs()}
    assert off.commands_info()["available"] is False
    refused = run(off, root, command="echo hi")
    assert refused.status == "failed" and refused.error_code == "commands_disabled"
    assert "run_command" not in TOOLS  # the file tools' registry stays command-free


def test_api_lists_command_tools_and_cancels(runner, root):
    class _Adapter:
        async def list_models(self):
            return []

    app = TestClient(create_app(_Adapter(), token=TOKEN, tools=runner))
    listed = app.get("/tools", headers={"X-Agent-Token": TOKEN}).json()
    ids = {t["id"]: t["risk"] for t in listed["tools"]}
    assert ids["run_command"] == "command" and ids["stop_command"] == "control"
    assert listed["commands"]["available"] is True and listed["commands"]["shell"] in (
        "bash",
        "sh",
    )
    cancel = app.post(
        "/tools/cancel", headers={"X-Agent-Token": TOKEN}, json={"call_id": "nothing"}
    )
    assert cancel.status_code == 200 and cancel.json() == {"cancelled": False}
