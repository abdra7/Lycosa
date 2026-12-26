"""F-21: commands that ran without a question although they read outside the
workspace, wrote a file, started a program or threw something away. Each line was
run for real once: `05_QA_Security/Sprint_21_Scripts` in the project's notes."""

import pytest

from app.agent_runtime.commands import decide

READS_OUTSIDE = [
    "cd && cat .ssh/id_rsa",  # `cd` alone goes home
    "cd --; cat .ssh/id_rsa",
    "cd - && cat x",
    "cat < ../diary.txt",
    "cat < /home/me/.ssh/id_rsa",
    "cat '<' ../diary.txt",  # a file called <, and another one
    "grep -e. ../diary.txt",  # with -e the first word is a file, not the pattern
    "grep --regexp=. ../diary.txt",
    "rg -e. ../diary.txt",
    "grep -f/etc/passwd x",
    "date -f ../diary.txt",
    "wc --files0-from=../diary.txt",
    "sort --files0-from=../diary.txt",
    "du --files0-from=../diary.txt",
    "file -f../diary.txt",
    "find . -files0-from ../diary.txt",
    "git blame --contents=../diary.txt report.txt",
    "git diff --no-index a.txt b.txt",
    "git diff a.txt 'C:\\Users\\me\\secret.txt'",
    "git -C a diff ../../secret.txt",
    "cat .*/secret.txt",  # .* is also the folder above
    "echo ~/.ssh/*",
    "grep -R x .",  # follows links
    "find -L . -name x",
]
WRITES = [
    "sort -oreport.txt data.csv",
    "sort --outp=report.txt data.csv",
    "sort -uo report.txt data.csv",
    "uniq data.csv report.txt",
    "uniq -c data.csv report.txt",
    "uniq *.txt",
    "echo x 1<>report.txt",
    "echo x &>> report.txt",
    "git log --outpu=report.txt",
    "tree -oreport.txt",
    "tree -L 1 -R -H .",
    "echo hi | less -oreport.txt",
    "file -bC -m x.py",
    "date 010100002030",
    "date -s 2030-01-01",
]
STARTS = [
    "printf -v PATH %s bin; ls",
    "printf -vPATH %s bin; ls",
    "git grep -O./evil.sh hello",
    "git grep --open-files-in-pager=./evil.sh hello",
    "git grep --open=./evil.sh hello",
    "git log --show-signature",
    "git cat-file --filters HEAD:x",
    "sort -S1b --compress-program=./evil.sh data.csv",
    "rg --hyperlink-format=x{host} --hostname-bin=./evil.sh x",
    "rg --pre ./evil.sh x",
    "rg x *",  # a file can be called --pre=evil.sh
    "less +!evil x",
]
THROWS_AWAY = ["git reflog expire --expire=now --all", "git reflog delete HEAD@1"]
READ_AS_SOMETHING_ELSE = [  # the shell sees `rm`, and it has to be seen here
    "ls # it's\nrm report.txt # it's",
    "echo $'\\'\\''; rm report.txt; echo \\'",
    "echo `echo \\`rm report.txt\\`` \\`",
    "echo $(ls # ) '\nrm report.txt # '\necho a)",
    'echo "$(echo ")"; rm report.txt)"',
    "ls; f() (rm report.txt); f",
]
UNASKED = READS_OUTSIDE + WRITES + STARTS + THROWS_AWAY + READ_AS_SOMETHING_ELSE


@pytest.mark.parametrize("command", UNASKED)
def test_it_asks_and_plan_refuses(command):
    assert decide(command, mode="agent", allow=[], deny=[]).action == "ask"
    assert decide(command, mode="autonomous", allow=[], deny=[]).action == "ask"
    assert decide(command, mode="plan", allow=[], deny=[]).action == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "Get-Content ..\\secret.txt",  # a backslash is no escape there
        "cat ..\\..\\secret.txt",
        "Get-Content -Path:../secret.txt",
        "Get-Content -LiteralPath:C:\\Users\\me\\secret.txt",
        "Get-Content a.txt,../secret.txt",
        "Get-Content FileSystem::C:\\Users\\me\\secret.txt",
        "Get-ChildItem HKCU:\\Software",
        "Get-Content –Path:../secret.txt",
        "echo @(Remove-Item report.txt)",
        "echo a(Remove-Item report.txt)",
        "echo x,(Remove-Item report.txt)",
        "echo a\\;Remove-Item report.txt",
        "echo 'a’; Remove-Item report.txt; echo ’b'",
        "echo <# ' #> ; Remove-Item report.txt",
        "git log a,--output=report.txt",
        "cd; Get-Content secret.txt",
    ],
)
def test_powershell_has_its_own_words(command):
    assert decide(command, mode="agent", allow=[], deny=[], shell="powershell").action == "ask"
    assert decide(command, mode="plan", allow=[], deny=[], shell="powershell").action == "deny"


def test_a_folder_that_an_earlier_part_opened_counts():
    def asks(command, cwd):
        return decide(command, mode="agent", allow=["cd *"], deny=[], cwd=cwd).action == "ask"

    assert asks("cd ../.. && cat ../diary.txt", "a/b")  # inside, seen from a/b
    assert not asks("cd ../.. && cat diary.txt", "a/b")
    assert not asks("cd .. && ls", "src")
    assert asks("cd /etc && cat passwd", ".")  # the rule is about the cd only
    assert asks("cd $X; cat passwd", ".")


def test_a_rule_is_about_the_command_and_not_about_its_output():
    allow = ["npm run *", "echo done"]
    for command in (
        "npm run build > report.txt",
        "npm run build >> ../../.bashrc",
        "echo done > report.txt",
        "npm run build < ../secret.txt",
        "npm run build # '\nrm report.txt # '",
    ):
        decision = decide(command, mode="autonomous", allow=allow, deny=[])
        assert decision.action == "ask", command
    assert decide("npm test > a.txt", mode="agent", allow=[], deny=[]).suggestions == []
    assert decide("npm run build 2>&1", mode="agent", allow=allow, deny=[]).action == "allow"
    assert decide("npm run x > a", mode="agent", allow=[], deny=["npm run *"]).action == "deny"


@pytest.mark.parametrize(
    "command",
    [
        "ls -lah src",
        "cat *.md",
        "wc -c < data.csv",
        "head -20 README.md",
        "tail -n +2 data.csv",
        'grep -rn --include="*.py" "def " .',
        "grep -i -A3 -B2 error log.txt",
        "grep -rnw . -e pattern",
        "rg -l foo -g '*.ts'",
        "rg --files",
        'find . -not -path "./node_modules/*" -name "*.js" -mtime -1',
        "sort -t, -k3,3nr expenses.csv | head -3",
        "cut -d, -f2 data.csv | sort | uniq -c | sort -rn",
        "du -h --max-depth=1",
        "tree -a -I node_modules -L 2",
        "diff -u old.py new.py",
        "date +%Y-%m-%d",
        "echo $PATH",
        "printf '%s\\n' hello",
        "ls -la 2>/dev/null || echo none",
        "# list the files\nls -la",
        "git status --short",
        'git log --since="2 weeks ago" --pretty=format:"%h %s" -n 5',
        "git diff --name-only HEAD~1",
        "git show HEAD:src/app.py",
        "git ls-files --others --exclude-standard",
        "git blame -L 10,20 app.py",
        "git shortlog -sn",
        "git grep -n TODO",
        "git reflog -5",
        "git -C sub status",
    ],
)
def test_ordinary_reading_still_runs(command):
    assert decide(command, mode="plan", allow=[], deny=[]).action == "allow"


@pytest.mark.parametrize(
    "command",
    [
        "Get-ChildItem -Recurse -Filter *.py",
        "Get-Content .\\src\\app.py -TotalCount 20",
        "cd src; ls",
        'Get-Content data.csv | Select-String "tea"',
        "git log --oneline -5",
    ],
)
def test_ordinary_reading_still_runs_in_powershell(command):
    assert decide(command, mode="plan", allow=[], deny=[], shell="powershell").action == "allow"


def test_the_computer_is_asked_about_the_files_and_not_about_the_words():
    def look(command, **options):
        return decide(command, mode="agent", allow=["npm run *"], deny=[], **options).look

    found = look("cd src && cat a.txt < b.txt | grep x; git status", cwd="lab")
    assert found.folders == ["lab", "lab/src"]
    assert found.paths == ["src", "a.txt", "b.txt"] and found.git
    assert look("echo hello; pwd") is None and look("npm run build") is None
    assert look("git -C sub log").paths == ["sub"]
