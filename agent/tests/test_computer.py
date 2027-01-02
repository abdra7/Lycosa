"""Programs, sound, screen and mouse (ADR-096), with a stand-in for Lycosa's own program: what
is offered, what is signed, and what the helper gets and says."""

import base64
import hashlib
import json
import os
import stat
import sys
import time
from types import SimpleNamespace

import pytest

from lycosa_agent.workspace import computer as computers
from lycosa_agent.workspace.computer import Computer
from lycosa_agent.workspace.tools import COMPUTER_TOOLS, TOOLS, ToolRunner, sign_approval

TOKEN = "node-token-0123456789abcdef"
JPEG = b"\xff\xd8\xff" + b"x" * 30
HELPER = """#!{python}
import base64, hashlib, json, os, sys
asked = json.load(sys.stdin)
assert sys.argv[1:] == ["--pc"]
args = asked["arguments"]
if args.get("name") == "env":
    print(json.dumps({{"result": sorted(os.environ)}}))
elif args.get("name") == "broken":
    print("not json")
elif args.get("name") == "missing":
    print(json.dumps({{"error": "There is no such program"}}))
elif asked["tool"] == "look_at_screen":
    data = {picture!r}
    print(json.dumps({{"result": {{"window": "Mail"}}, "picture": {{
        "media_type": "image/jpeg", "base64": base64.b64encode(data).decode(),
        "sha256": hashlib.sha256(data).hexdigest()}}}}))
else:
    print(json.dumps({{"result": asked}}))
"""


@pytest.fixture
def pc(tmp_path, monkeypatch):
    program = tmp_path / "lycosa"
    program.write_text(HELPER.format(python=sys.executable, picture=JPEG))
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    if os.name == "nt":  # Windows starts no file by its first line
        script, program = program, tmp_path / "lycosa.cmd"
        program.write_text(f'@"{sys.executable}" "{script}" %*\n')
    monkeypatch.setattr(computers.sys, "platform", "win32")
    folder = tmp_path / "lab"
    folder.mkdir()

    class Pc:
        runner = ToolRunner(
            [str(folder)], TOKEN, tmp_path / "checkpoints", computer=Computer(str(program))
        )
        count = 0

        def run(self, tool, signed=None, **arguments):
            self.count += 1
            call, expires = f"c{self.count}", int(time.time()) + 300
            workspace = next(iter(self.runner.workspaces))
            signature = sign_approval(
                TOKEN,
                call_id=call,
                tool=tool,
                arguments=arguments if signed is None else signed,
                workspace=workspace,
                expires_at=expires,
            )
            return self.runner.run(
                call_id=call,
                tool=tool,
                arguments=arguments,
                workspace=workspace,
                approval={"signature": signature, "expires_at": expires},
            )

    return Pc()


def test_it_is_offered_only_where_the_owner_turned_it_on(tmp_path, pc):
    offered = {t["id"]: t["risk"] for t in pc.runner.tool_defs()}
    assert set(COMPUTER_TOOLS) <= set(offered)
    assert offered["look_at_screen"] == "view" and offered["click_screen"] == "screen"
    off = ToolRunner([str(tmp_path / "lab")], TOKEN, tmp_path / "c2")
    assert {t["id"] for t in off.tool_defs()} == set(TOOLS)
    gone = ToolRunner(
        [str(tmp_path / "lab")], TOKEN, tmp_path / "c3", computer=Computer(str(tmp_path / "no"))
    )
    assert {t["id"] for t in gone.tool_defs()} == set(TOOLS)


def test_a_call_reaches_the_program_as_it_was_signed(pc):
    done = pc.run("click_screen", x=-20, y=40, does="opens", what='button "Öffnen"')
    assert done.status == "succeeded"
    assert done.result == {
        "tool": "click_screen",
        "arguments": {"x": -20, "y": 40, "does": "opens", "what": 'button "Öffnen"'},
    }
    other = pc.run("open_program", signed={"name": "Paint"}, name="Terminal")
    assert other.status == "denied" and other.error_code == "approval_required"


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("open_program", {}),
        ("open_website", {"url": "file:///C:/Windows/system32/cmd.exe"}),
        ("open_website", {"url": 'https://x.example" --do'}),
        ("set_sound", {"action": "set", "percent": 101}),
        ("click_screen", {"x": 1, "y": 1}),
        ("press_keys", {"keys": "ctrl + s", "does": "writes"}),
        ("type_text", {"text": "", "does": "writes"}),
    ],
)
def test_what_is_wrong_never_reaches_the_program(pc, monkeypatch, tool, arguments):
    monkeypatch.setattr(pc.runner.computer, "act", lambda *_: pytest.fail("it ran"))
    done = pc.run(tool, **arguments)
    assert done.status == "failed" and done.error_code == "invalid_arguments"


def test_the_picture_stands_apart(pc):
    done = pc.run("look_at_screen").public()
    assert done["result"] == {"window": "Mail"}
    assert base64.b64decode(done["picture"]["base64"]) == JPEG
    assert done["picture"]["sha256"] == hashlib.sha256(JPEG).hexdigest()


def test_lycosas_own_browsers_are_named_so_that_none_is_taken_for_the_users(pc):
    """Both can be the same program: the address opened in the user's (F-68)."""
    pc.runner.browsers = SimpleNamespace(processes=lambda: [41, 42])
    done = pc.run("open_website", url="https://example.com/")
    assert done.result["own"] == [41, 42]


def test_faults_are_said_and_secrets_stay_here(pc, monkeypatch):
    assert pc.run("open_program", name="missing").error == "There is no such program"
    assert "no answer" in pc.run("open_program", name="broken").error
    monkeypatch.setenv("LYCOSA_API_KEY", "x")
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    seen = json.loads(json.dumps(pc.run("open_program", name="env").result))
    assert "PATH" in seen and not [k for k in seen if "LYCOSA" in k or "TOKEN" in k]
