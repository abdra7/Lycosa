"""Who may run which terminal command (ADR-049), like Claude Code's Bash
permissions.

- A built-in **read-only set** (ls, cat, pwd, head, tail, grep, find, wc,
  which, diff, stat, du, cd and read-only git, …) runs without asking, on
  paths inside the workspace.
- Every other command asks: Yes / Yes and don't ask again (an allow rule such
  as `npm run *`, saved per workspace) / No with feedback.
- A compound command (`&&`, `||`, `;`, `|`, `|&`, `&`, newlines, subshells,
  `$(…)` and backticks) runs without asking only if **every** part is
  allowed. A deny rule on any part blocks the whole command.
- Anything this parser does not understand (here-docs, control flow, script
  blocks, unbalanced quotes) always asks.
- Plan mode runs the read-only set only, never in the background.

This decides prompts, not safety boundaries: it is not a sandbox (see ADR-049).
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field

SEPARATORS = ("&&", "||", "|&", ";", "|", "&", "\n")
_CONTROL_WORDS = {
    "if", "then", "else", "elif", "fi", "for", "while", "until", "do", "done", "case",
    "esac", "function", "select", "[[", "]]", "time", "coproc",
}  # fmt: skip
_REDIRECT = re.compile(r"^(\d*|&)(>&|<&|>>|>\||>|<<<|<)(.*)$", re.S)
_GLOB = re.compile(r"[*?\[]")
_SUBST = "\x00SUBST\x00"


class Unparseable(Exception):
    pass


@dataclass
class Sub:
    words: list[str] = field(default_factory=list)
    unquoted_glob: bool = False
    expands: bool = False  # a $variable / ~ / $(…) in some word
    first_expands: bool = False  # …in the command name itself
    assigns: bool = False  # FOO=bar prefix
    writes: list[str] = field(default_factory=list)  # output redirect targets

    @property
    def text(self) -> str:
        return " ".join(self.words)


# --- parsing --------------------------------------------------------------------


def _matching(text: str, start: int, open_: str, close: str) -> int:
    """Index of the bracket closing the one opened just before `start`."""
    depth, i, quote = 1, start, None
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "\\":
            i += 2
            continue
        elif ch == open_:
            depth += 1
        elif ch == close:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise Unparseable("unbalanced brackets")


def parse(command: str) -> list[Sub]:
    """Split a command into simple commands, including the ones nested in
    subshells and command substitutions. Raises Unparseable."""
    subs: list[Sub] = []
    _parse_into(command, subs, depth=0)
    if not subs:
        raise Unparseable("empty command")
    return subs


def _parse_into(command: str, subs: list[Sub], depth: int) -> None:
    if depth > 8:
        raise Unparseable("too deeply nested")
    if "<<" in command.replace("<<<", ""):
        raise Unparseable("here-documents are not checked")
    current = Sub()
    word: list[str] = []
    in_word = False  # a word has started (possibly empty quotes)
    word_glob = False  # an unquoted * ? or [ in this word
    word_expands = False
    pending_redirect: str | None = None  # operator waiting for its target
    i, n = 0, len(command)

    def end_word() -> None:
        nonlocal word, in_word, word_glob, word_expands, pending_redirect
        if not in_word:
            return
        text = "".join(word)
        if pending_redirect is not None:
            if pending_redirect.startswith(">") and text not in ("/dev/null", "NUL", "nul"):
                if not (pending_redirect == ">&" and (text.isdigit() or text == "-")):
                    current.writes.append(text)
            pending_redirect = None
        else:
            match = _REDIRECT.match(text) if text[:1] in "<>&" or text[:1].isdigit() else None
            if match:
                op, target = match.group(2), match.group(3)
                if not target:
                    pending_redirect = op
                elif op.startswith(">") and target not in ("/dev/null", "NUL", "nul"):
                    if not (op == ">&" and (target.isdigit() or target == "-")):
                        current.writes.append(target)
            elif not current.words and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", text, re.S):
                current.assigns = True
            else:
                if not current.words:
                    if text in _CONTROL_WORDS:
                        raise Unparseable("control flow is not checked")
                    current.first_expands = word_expands
                current.words.append(text)
                current.expands = current.expands or word_expands
                current.unquoted_glob = current.unquoted_glob or word_glob
        word, in_word, word_glob, word_expands = [], False, False, False

    def end_sub() -> None:
        nonlocal current
        end_word()
        if pending_redirect is not None:
            raise Unparseable("a redirect has no target")
        if current.words or current.writes or current.assigns:
            if not current.words:
                current.words = [":"]  # e.g. "> file" or "FOO=1" alone
            subs.append(current)
        current = Sub()

    while i < n:
        ch = command[i]
        two = command[i : i + 2]
        if ch == "'":
            end = command.find("'", i + 1)
            if end < 0:
                raise Unparseable("unbalanced quote")
            word.append(command[i + 1 : end])
            in_word = True
            i = end + 1
            continue
        if ch == '"':
            j = i + 1
            buf: list[str] = []
            while True:
                if j >= n:
                    raise Unparseable("unbalanced quote")
                c = command[j]
                if c == "\\" and j + 1 < n and command[j + 1] in '"\\$`\n':
                    buf.append(command[j + 1])
                    j += 2
                    continue
                if c == '"':
                    break
                if command.startswith("$(", j):
                    close = _matching(command, j + 2, "(", ")")
                    _parse_into(command[j + 2 : close], subs, depth + 1)
                    buf.append(_SUBST)
                    word_expands = True
                    j = close + 1
                    continue
                if c == "`":
                    close = command.find("`", j + 1)
                    if close < 0:
                        raise Unparseable("unbalanced backtick")
                    _parse_into(command[j + 1 : close], subs, depth + 1)
                    buf.append(_SUBST)
                    word_expands = True
                    j = close + 1
                    continue
                if c == "$":
                    word_expands = True
                buf.append(c)
                j += 1
            word.append("".join(buf))
            in_word = True
            i = j + 1
            continue
        if ch == "\\":
            if i + 1 < n and command[i + 1] == "\n":
                i += 2
                continue
            if i + 1 < n:
                word.append(command[i + 1])
                in_word = True
            i += 2
            continue
        if command.startswith("$(", i):
            if command.startswith("$((", i):
                raise Unparseable("arithmetic is not checked")
            close = _matching(command, i + 2, "(", ")")
            _parse_into(command[i + 2 : close], subs, depth + 1)
            word.append(_SUBST)
            in_word, word_expands = True, True
            i = close + 1
            continue
        if ch == "`":
            close = command.find("`", i + 1)
            if close < 0:
                raise Unparseable("unbalanced backtick")
            _parse_into(command[i + 1 : close], subs, depth + 1)
            word.append(_SUBST)
            in_word, word_expands = True, True
            i = close + 1
            continue
        if ch in "<>" and command.startswith(("<(", ">("), i):
            close = _matching(command, i + 2, "(", ")")
            _parse_into(command[i + 2 : close], subs, depth + 1)
            word.append(_SUBST)
            in_word, word_expands = True, True
            i = close + 1
            continue
        if ch == "(" and not in_word:
            end_sub()
            close = _matching(command, i + 1, "(", ")")
            _parse_into(command[i + 1 : close], subs, depth + 1)
            i = close + 1
            continue
        if ch in "{}" and not in_word and (i + 1 >= n or command[i + 1] in " \t\n;"):
            if ch == "{" and current.words:
                raise Unparseable("script blocks are not checked")
            end_sub()
            i += 1
            continue
        if ch in "{}":
            raise Unparseable("braces are not checked")
        if two in ("&&", "||", "|&") or ch in ";|\n":
            if ch == "|" and in_word and word and word[-1] == ">":
                word.append("|")  # >| clobber
                i += 1
                continue
            end_sub()
            i += 2 if two in ("&&", "||", "|&") else 1
            continue
        if ch == "&":
            if in_word and word and word[-1] in "<>":
                word.append("&")  # 2>&1, >&2
                i += 1
                continue
            if command.startswith("&>", i):
                end_word()
                word, in_word = ["&", ">"], True
                i += 2
                continue
            end_sub()
            i += 1
            continue
        if ch in " \t\r":
            end_word()
            i += 1
            continue
        if ch in "<>":
            # a redirect starts a new word unless it follows a file descriptor digit
            if in_word and not "".join(word).isdigit() and word[-1] not in "<>&":
                end_word()
            word.append(ch)
            in_word = True
            i += 1
            continue
        if ch == "$" or (ch == "~" and not in_word):
            word_expands = True
        if ch in "*?[":
            word_glob = True
        word.append(ch)
        in_word = True
        i += 1
    end_sub()


# --- read-only commands -----------------------------------------------------------

_READ_ONLY = {
    "ls", "dir", "cat", "echo", "printf", "pwd", "head", "tail", "grep", "egrep", "fgrep",
    "rg", "find", "wc", "which", "where", "diff", "stat", "du", "cd", "file", "tree", "sort",
    "uniq", "cut", "basename", "dirname", "realpath", "readlink", "date", "whoami", "true",
    "false", ":", "type", "nl", "less", "more", "cmp", "md5sum", "sha1sum", "sha256sum",
}  # fmt: skip
_POWERSHELL_READ_ONLY = {
    "get-childitem", "gci", "get-content", "gc", "get-location", "gl", "select-string",
    "sls", "test-path", "get-item", "gi", "measure-object", "resolve-path", "write-output",
    "write-host", "get-command", "gcm", "set-location", "sl", "chdir",
}  # fmt: skip
_FIND_UNSAFE = {
    "-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls",
}  # fmt: skip
_GIT_READ = {
    "status", "diff", "log", "show", "branch", "rev-parse", "ls-files", "blame", "remote",
    "tag", "describe", "shortlog", "grep", "ls-tree", "cat-file", "reflog", "rev-list",
}  # fmt: skip
_GIT_LISTING_FLAGS = {
    "-a", "-r", "-v", "-vv", "--all", "--remotes", "--list", "-l", "--show-current",
    "--verbose", "--no-color", "--merged", "--no-merged", "--contains",
}  # fmt: skip
_WRITE_FLAGS = {
    "sort": ("-o", "--output"),
    "file": ("-m", "--magic-file", "-f", "--files-from", "-C", "--compile"),
    "tree": ("-o",),
    "rg": ("--pre",),
    "diff": ("--to-file", "--from-file"),
}
# commands that run another command: a wildcard rule never approves them
_WRAPPERS = {
    "env", "xargs", "timeout", "nice", "nohup", "time", "watch", "sudo", "doas", "su",
    "exec", "eval", "command", "builtin", "bash", "sh", "zsh", "dash", "fish", "pwsh",
    "powershell", "cmd", "cmd.exe", "source", ".", "start-process", "invoke-expression",
    "iex", "runas", "parallel", "script", "stdbuf", "ionice", "chroot", "unshare",
}  # fmt: skip
# commands whose second word picks what they do: a remembered rule keeps it
_HAS_SUBCOMMAND = {
    "npm", "npx", "pnpm", "yarn", "bun", "deno", "git", "docker", "cargo", "pip", "pip3",
    "uv", "poetry", "go", "dotnet", "kubectl", "make", "gradle", "mvn", "flutter", "dart",
    "composer", "bundle", "rails", "php", "artisan", "gh", "brew", "winget", "choco",
    "conda", "rustup", "terraform", "helm", "ng", "nx", "turbo", "vite", "next",
}  # fmt: skip


def _outside(arg: str, cwd: str) -> bool:
    """Whether a path argument points outside the workspace."""
    if arg.startswith(("/", "~", "\\")) or re.match(r"^[A-Za-z]:", arg):
        return True
    if "$" in arg or _SUBST in arg:
        return True
    joined = posixpath.normpath(posixpath.join(cwd or ".", arg.replace("\\", "/")))
    return joined == ".." or joined.startswith("../")


def _args(words: list[str]) -> list[str]:
    return [w for w in words[1:] if not w.startswith("-")]


def is_read_only(sub: Sub, cwd: str = ".", shell: str = "bash") -> bool:
    if sub.writes or sub.assigns or sub.first_expands or not sub.words:
        return False
    name = sub.words[0]
    lowered = name.lower()
    if shell == "powershell" and lowered in _POWERSHELL_READ_ONLY:
        return not any(_outside(a, cwd) for a in _args(sub.words))
    if name not in _READ_ONLY and name != "git":
        return False
    args = sub.words[1:]
    flags = [a.split("=", 1)[0] for a in args if a.startswith("-")]
    if any(f in _WRITE_FLAGS.get(name, ()) for f in flags):
        return False
    if name == "find":
        if any(a in _FIND_UNSAFE for a in args) or sub.unquoted_glob:
            return False
    if name == "sort" and sub.unquoted_glob:
        return False
    if name == "git":
        return _git_read_only(sub, cwd)
    paths = [a for a in args if not a.startswith("-")]
    if name in ("echo", "printf", "date", "whoami", "true", "false", ":", "which", "where"):
        paths = []  # their words are not paths
    if name in ("grep", "egrep", "fgrep", "rg") and paths:
        paths = paths[1:]  # the first is the pattern
    return not any(_outside(p, cwd) for p in paths)


def _git_read_only(sub: Sub, cwd: str) -> bool:
    words = sub.words[1:]
    i = 0
    while i < len(words) and words[i].startswith("-"):
        flag = words[i]
        if flag in ("--no-pager", "--no-optional-locks", "-P"):
            i += 1
            continue
        if flag == "-C" and i + 1 < len(words):
            if _outside(words[i + 1], cwd):
                return False
            i += 2
            continue
        return False  # -c, --exec-path, --git-dir…: can run or redirect anything
    if i >= len(words) or words[i] not in _GIT_READ:
        return False
    sub_name, rest = words[i], words[i + 1 :]
    if sub.unquoted_glob:
        return False
    flags = [w.split("=", 1)[0] for w in rest if w.startswith("-")]
    if any(f in ("--output", "--ext-diff", "--textconv", "-o") for f in flags):
        return False
    if sub_name in ("branch", "tag", "remote"):
        if any(not w.startswith("-") for w in rest) and sub_name != "branch":
            return False
        if sub_name == "branch" and (
            any(w not in _GIT_LISTING_FLAGS for w in rest if w.startswith("-"))
            or (rest and not all(w.startswith("-") for w in rest))
        ):
            return False
        if sub_name == "tag" and any(w not in ("-l", "--list", "-n") for w in rest):
            return False
        if sub_name == "remote" and any(w not in ("-v", "--verbose") for w in rest):
            return False
    paths = [w for w in rest if not w.startswith("-")]
    return not any(_outside(p, cwd) for p in paths if "/" in p or p.startswith(".."))


# --- rules ------------------------------------------------------------------------


def _rule_regex(pattern: str) -> re.Pattern[str]:
    pattern = " ".join(pattern.split())
    if pattern.endswith(" *"):
        # "npm run *" also matches plain "npm run"
        head = pattern[:-2]
        body = ".*".join(re.escape(p) for p in head.split("*"))
        return re.compile(rf"^{body}(?: .*)?$", re.S)
    return re.compile("^" + ".*".join(re.escape(p) for p in pattern.split("*")) + "$", re.S)


def matches(pattern: str, sub: Sub) -> bool:
    if sub.first_expands or sub.assigns or not sub.words:
        return False
    if "*" in pattern and sub.words[0].lower() in _WRAPPERS:
        return False
    return bool(_rule_regex(pattern).match(sub.text))


def valid_rule(pattern: str) -> bool:
    text = " ".join(pattern.split())
    if not text or len(text) > 500 or "\x00" in text:
        return False
    first = text.split(" ", 1)[0]
    return "*" not in first  # like Claude Code: the * goes after the command


def suggest(sub: Sub) -> str:
    """The rule "Yes, and don't ask again" saves for this part."""
    words = sub.words
    if words[0].lower() in _WRAPPERS:
        return " ".join(words)  # exact only
    if len(words) >= 2 and not words[1].startswith("-") and _SUBST not in words[1]:
        if words[0] in _HAS_SUBCOMMAND or len(words) > 2:
            return f"{words[0]} {words[1]} *"
        return f"{words[0]} {words[1]}"
    return " ".join(w for w in words if _SUBST not in w) or words[0]


# --- the decision -----------------------------------------------------------------


@dataclass
class Decision:
    action: str  # allow | ask | deny
    reason: str
    suggestions: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)


def decide(
    command: str,
    *,
    mode: str,
    allow: list[str],
    deny: list[str],
    cwd: str = ".",
    shell: str = "bash",
    background: bool = False,
) -> Decision:
    try:
        subs = parse(command)
    except Unparseable as exc:
        if mode == "plan":
            return Decision("deny", f"Plan mode runs read-only commands only ({exc})")
        return Decision("ask", f"This command needs your approval ({exc})")
    parts = [s.text.replace(_SUBST, "$(…)") for s in subs]
    for sub in subs:
        for rule in deny:
            if matches(rule, sub):
                return Decision("deny", f"Blocked by your rule: {rule}", parts=parts)
    if mode == "plan":
        if background or not all(is_read_only(s, cwd, shell) for s in subs):
            return Decision("deny", "Plan mode runs read-only commands only", parts=parts)
        return Decision("allow", "read-only", parts=parts)
    pending = [
        s for s in subs if not is_read_only(s, cwd, shell) and not any(matches(r, s) for r in allow)
    ]
    if not pending:
        return Decision("allow", "read-only or allowed by your rules", parts=parts)
    suggestions: list[str] = []
    for sub in pending:
        rule = suggest(sub)
        if rule not in suggestions and valid_rule(rule):
            suggestions.append(rule)
    return Decision("ask", "This command needs your approval", suggestions, parts)
