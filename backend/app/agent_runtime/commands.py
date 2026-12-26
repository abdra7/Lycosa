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
  blocks, unbalanced quotes) always asks. So does an option of a read-only
  command that isn't listed here: many can write a file or start a program (F-21).
- What a command's text can't show, a link that leads out of the workspace or a
  program that the repository's settings make Git start, the computer's agent
  looks up before a read-only command runs (`Decision.look`).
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
_REDIRECTS = ("<<<", "<>", ">>", ">|", ">&", "<&", ">", "<")  # the longest first
_NOWHERE = ("/dev/null", "NUL", "nul")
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
    reads: list[str] = field(default_factory=list)  # input redirect sources

    @property
    def text(self) -> str:
        return " ".join(self.words)


# --- parsing --------------------------------------------------------------------


# PowerShell reads these as quotes, dashes and spaces of its own, and a backtick
# as its escape: a command with one of them may not be what it looks like
_POWERSHELL_ODD = re.compile("[`\\u0080-\\u00a0\\u1680\\u2000-\\u206f\\u3000\\ufeff]|<#|@[({'\"]")


def _end_of_double(text: str, i: int, shell: str) -> int:
    """Index of the double quote closing the one opened just before `i`."""
    while i < len(text):
        if text[i] == "\\" and shell != "powershell":
            i += 2
        elif text[i] == '"':
            return i
        elif text.startswith("$(", i):
            i = _matching(text, i + 2, shell) + 1
        elif text[i] == "`":
            i = _end_of_backticks(text, i + 1) + 1
        else:
            i += 1
    raise Unparseable("unbalanced quote")


def _end_of_backticks(text: str, i: int) -> int:
    end = text.find("`", i)
    if end < 0:
        raise Unparseable("unbalanced backtick")
    if "\\" in text[i:end]:  # it can hide another pair of backticks
        raise Unparseable("a backslash between backticks is not checked")
    return end


def _matching(text: str, start: int, shell: str) -> int:
    """Index of the parenthesis closing the one opened just before `start`."""
    depth, i = 1, start
    while i < len(text):
        ch = text[i]
        if ch == "'":
            if text[i - 1] == "$" and shell != "powershell":
                raise Unparseable("$'…' is not checked")
            i = text.find("'", i + 1)
            if i < 0:
                raise Unparseable("unbalanced quote")
        elif ch == '"':
            i = _end_of_double(text, i + 1, shell)
        elif ch == "`":
            i = _end_of_backticks(text, i + 1)
        elif ch == "\\" and shell != "powershell":
            i += 1
        elif ch == "#" and text[i - 1] in " \t\n;|&(":
            raise Unparseable("a comment in brackets is not checked")
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    raise Unparseable("unbalanced brackets")


def parse(command: str, shell: str = "bash") -> list[Sub]:
    """Split a command into simple commands, including the ones nested in
    subshells and command substitutions. Raises Unparseable."""
    if shell == "powershell" and _POWERSHELL_ODD.search(command):
        raise Unparseable("this PowerShell syntax is not checked")
    subs: list[Sub] = []
    _parse_into(command, subs, 0, shell)
    if not subs:
        raise Unparseable("empty command")
    return subs


def _parse_into(command: str, subs: list[Sub], depth: int, shell: str) -> None:
    if depth > 8:
        raise Unparseable("too deeply nested")
    if "<<" in command.replace("<<<", ""):
        raise Unparseable("here-documents are not checked")
    escapes = shell != "powershell"  # there a backslash is only a part of a path
    current = Sub()
    word: list[str] = []
    in_word = False  # a word has started (possibly empty quotes)
    word_glob = False  # an unquoted * ? or [ in this word
    word_expands = False
    plain = True  # nothing in this word was quoted
    redirect: str | None = None  # operator waiting for its target
    i, n = 0, len(command)

    def end_word() -> None:
        nonlocal word, in_word, word_glob, word_expands, plain, redirect
        if not in_word:
            return
        text = "".join(word)
        if redirect is not None:
            to_descriptor = redirect in (">&", "<&") and (text.isdigit() or text == "-")
            if not to_descriptor and text not in _NOWHERE and redirect != "<<<":
                if ">" in redirect:
                    current.writes.append(text)
                else:
                    current.reads.append(text)
            redirect = None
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
        word, in_word, word_glob, word_expands, plain = [], False, False, False, True

    def end_sub() -> None:
        nonlocal current
        end_word()
        if redirect is not None:
            raise Unparseable("a redirect has no target")
        if current.words or current.writes or current.reads or current.assigns:
            if not current.words:
                current.words = [":"]  # e.g. "> file" or "FOO=1" alone
            subs.append(current)
        current = Sub()

    def substitute(start: int, end: int) -> None:
        nonlocal in_word, word_expands
        _parse_into(command[start:end], subs, depth + 1, shell)
        word.append(_SUBST)
        in_word = word_expands = True

    while i < n:
        ch = command[i]
        two = command[i : i + 2]
        if ch == "#" and not in_word:  # a comment, to the end of the line
            end = command.find("\n", i)
            i = n if end < 0 else end
            continue
        if escapes and two in ("$'", '$"'):
            raise Unparseable("$'…' is not checked")
        if ch == "'":
            end = command.find("'", i + 1)
            if end < 0:
                raise Unparseable("unbalanced quote")
            word.append(command[i + 1 : end])
            in_word, plain = True, False
            i = end + 1
            continue
        if ch == '"':
            end = _end_of_double(command, i + 1, shell)
            in_word, plain = True, False
            j = i + 1
            while j < end:
                c = command[j]
                if escapes and c == "\\" and command[j + 1] in '"\\$`\n':
                    word.append(command[j + 1])
                    j += 2
                elif command.startswith("$(", j):
                    close = _matching(command, j + 2, shell)
                    substitute(j + 2, close)
                    j = close + 1
                elif c == "`":
                    close = _end_of_backticks(command, j + 1)
                    substitute(j + 1, close)
                    j = close + 1
                else:
                    word_expands = word_expands or c == "$"
                    word.append(c)
                    j += 1
            i = end + 1
            continue
        if ch == "\\" and escapes:
            if command[i + 1 : i + 2] == "\n":
                i += 2
                continue
            if i + 1 < n:
                word.append(command[i + 1])
                in_word, plain = True, False
            i += 2
            continue
        if command.startswith("$(", i):
            if command.startswith("$((", i):
                raise Unparseable("arithmetic is not checked")
            close = _matching(command, i + 2, shell)
            substitute(i + 2, close)
            i = close + 1
            continue
        if ch == "`":
            close = _end_of_backticks(command, i + 1)
            substitute(i + 1, close)
            i = close + 1
            continue
        if ch in "<>" and command.startswith(("<(", ">("), i):
            close = _matching(command, i + 2, shell)
            substitute(i + 2, close)
            i = close + 1
            continue
        if ch == "(" and not in_word:
            end_sub()
            close = _matching(command, i + 1, shell)
            _parse_into(command[i + 1 : close], subs, depth + 1, shell)
            i = close + 1
            continue
        if ch in "()":  # PowerShell runs what is in `a(…)`, and bash's f() is a function
            raise Unparseable("these brackets are not checked")
        if ch in "{}" and not in_word and (i + 1 >= n or command[i + 1] in " \t\n;"):
            if ch == "{" and current.words:
                raise Unparseable("script blocks are not checked")
            end_sub()
            i += 1
            continue
        if ch in "{}":
            raise Unparseable("braces are not checked")
        if two == "&>":  # both outputs: &> and &>>
            end_word()
            i += 3 if command.startswith("&>>", i) else 2
            redirect = ">"
            continue
        if two in ("&&", "||", "|&") or ch in ";|\n&":
            end_sub()
            i += 2 if two in ("&&", "||", "|&") else 1
            continue
        if ch in " \t\r":
            end_word()
            i += 1
            continue
        if ch in "<>":
            if in_word and plain and "".join(word).isdigit():
                word, in_word = [], False  # the number of a descriptor: 2>file
            end_word()
            if redirect is not None:
                raise Unparseable("a redirect has no target")
            redirect = next(op for op in _REDIRECTS if command.startswith(op, i))
            i += len(redirect)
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
# there these are names for cmdlets, whose parameters are not the program's
_POWERSHELL_ALIASES = {
    "ls", "dir", "cat", "echo", "pwd", "diff", "cd", "sort", "type", "where", "more",
}  # fmt: skip
_CHANGES_FOLDER = {"cd", "chdir", "sl", "set-location"}
_NO_PATHS = {"echo", "printf", "date", "whoami", "true", "false", ":", "which", "where"}
_SEARCHES = {"grep", "egrep", "fgrep", "rg"}
_ABOVE = re.compile(r"(^|[/\\])\.[^/\\]*[*?\[]")  # .* can match ..


@dataclass(frozen=True)
class _Options:
    """The options with which a command only reads. Any other one asks: many
    write a file (sort -o), start a program (git grep -O) or read their files
    from a list (wc --files0-from). Short ones without and with a value, then
    the long names, whole: GNU programs take `--outp` for `--output`."""

    short: str = ""
    valued: str = ""
    long: frozenset[str] = frozenset()


def _options(short: str = "", valued: str = "", long: str = "") -> _Options:
    return _Options(short, valued, frozenset(long.split()))


_GREP = _options(
    "EFGPivwxclLnHhoqsraIUzZTb",
    "eABCmd",
    "extended-regexp fixed-strings basic-regexp perl-regexp regexp ignore-case no-ignore-case "
    "invert-match word-regexp line-regexp count color colour files-with-matches "
    "files-without-match max-count only-matching quiet silent no-messages byte-offset "
    "with-filename no-filename line-number initial-tab null text binary-files directories "
    "include exclude exclude-dir recursive null-data after-context before-context context",
)
_CHECKSUM = _options("btz", "", "binary text tag zero")
# the commands that are not here have no option that does more than read
_OPTIONS = {
    "grep": _GREP,
    "egrep": _GREP,
    "fgrep": _GREP,
    "rg": _options(
        "ceFiIlnNHhopPqsSuUvwxa0",
        "gtTABCmjMrdE",
        "count count-matches regexp fixed-strings ignore-case case-sensitive smart-case "
        "invert-match word-regexp line-regexp files files-with-matches files-without-match "
        "line-number no-line-number with-filename no-filename only-matching pretty pcre2 quiet "
        "no-messages text multiline multiline-dotall glob iglob type type-not type-list "
        "after-context before-context context max-count max-columns max-columns-preview max-depth "
        "max-filesize replace encoding hidden no-hidden no-ignore no-ignore-vcs no-ignore-parent "
        "json stats sort sortr color colors heading no-heading vimgrep trim column no-column null "
        "crlf passthru threads no-config one-file-system",
    ),
    "wc": _options("cmlLw", "", "bytes chars lines max-line-length words total"),
    "sort": _options(
        "bdfghiMnrRVcCmsuz",
        "kt",
        "ignore-leading-blanks dictionary-order ignore-case general-numeric-sort month-sort "
        "human-numeric-sort numeric-sort random-sort version-sort reverse check stable unique "
        "zero-terminated key field-separator",
    ),
    "uniq": _options(
        "cduDiz",
        "fsw",
        "count repeated unique all-repeated group ignore-case skip-fields skip-chars check-chars "
        "zero-terminated",
    ),
    "du": _options(
        "abchklmsSxP0",
        "dBt",
        "all apparent-size bytes total human-readable summarize max-depth si separate-dirs "
        "one-file-system time exclude block-size threshold inodes null",
    ),
    "file": _options(
        "biLhkprszZ0NE",
        "FPe",
        "brief mime mime-type mime-encoding dereference no-dereference extension keep-going "
        "separator no-pad uncompress print0 raw",
    ),
    "tree": _options(
        "adfipshugDFqNQrtcUvCnAxJX",
        "LIP",
        "dirsfirst filesfirst noreport filelimit du si prune gitignore sort inodes device "
        "ignore-case matchdirs",
    ),
    "diff": _options(
        "abBcdeEHiNnpqstTuwyZ",
        "CUWFIL",
        "brief unified context side-by-side ignore-case ignore-all-space ignore-space-change "
        "ignore-blank-lines ignore-trailing-space ignore-tab-expansion new-file "
        "report-identical-files label width color suppress-common-lines text minimal normal "
        "no-dereference strip-trailing-cr speed-large-files",
    ),
    "date": _options("uRI", "d", "utc universal rfc-email rfc-3339 iso-8601 date"),
    "less": _options("nNrRsSFXiIegGmMwE"),
    "md5sum": _CHECKSUM,
    "sha1sum": _CHECKSUM,
    "sha256sum": _CHECKSUM,
}
_FIND_TESTS = {
    "-name", "-iname", "-path", "-ipath", "-wholename", "-iwholename", "-regex", "-iregex",
    "-regextype", "-type", "-maxdepth", "-mindepth", "-size", "-empty", "-mtime", "-mmin",
    "-atime", "-amin", "-ctime", "-cmin", "-newer", "-newermt", "-daystart", "-perm", "-user",
    "-group", "-nouser", "-nogroup", "-readable", "-writable", "-executable", "-links", "-inum",
    "-samefile", "-prune", "-print", "-print0", "-printf", "-ls", "-quit", "-depth", "-mount",
    "-xdev", "-true", "-false", "-not", "-and", "-or", "-a", "-o", "-P", "-H", "-E", "-s", "-x",
}  # fmt: skip
# a name in the folder that begins with "-" would be one of their options, and
# uniq writes into the second file
_NO_GLOB = {"find", "sort", "uniq", "rg", "tree", "file", "less", "git"}

_GIT_READ = {
    "status", "diff", "log", "show", "branch", "rev-parse", "ls-files", "blame", "remote",
    "tag", "describe", "shortlog", "grep", "ls-tree", "cat-file", "reflog", "rev-list",
}  # fmt: skip
_GIT_LISTING_FLAGS = {
    "-a", "-r", "-v", "-vv", "--all", "--remotes", "--list", "-l", "--show-current",
    "--verbose", "--no-color", "--merged", "--no-merged", "--contains",
}  # fmt: skip
_GIT_CHANGES = _options(
    "pusUwbRazMCBDWcmtr",
    "SGln",
    "stat shortstat numstat dirstat summary compact-summary name-only name-status patch no-patch "
    "patch-with-stat raw unified cached staged merge-base color no-color color-words color-moved "
    "word-diff word-diff-regex check full-index binary abbrev no-abbrev ignore-all-space "
    "ignore-space-change ignore-space-at-eol ignore-blank-lines ignore-cr-at-eol "
    "inter-hunk-context function-context diff-filter find-renames find-copies "
    "find-copies-harder no-renames minimal patience histogram diff-algorithm anchored text "
    "exit-code quiet relative no-relative pickaxe-regex pickaxe-all no-prefix src-prefix "
    "dst-prefix no-ext-diff no-textconv submodule reverse",
)
_GIT_HISTORY = _Options(
    _GIT_CHANGES.short + "iEFPgq",
    _GIT_CHANGES.valued + "L",
    _GIT_CHANGES.long
    | frozenset(
        "oneline graph decorate no-decorate decorate-refs all branches tags remotes glob since "
        "after until before author committer grep all-match invert-grep regexp-ignore-case "
        "extended-regexp fixed-strings perl-regexp format pretty date date-order topo-order "
        "author-date-order first-parent merges no-merges min-parents max-parents follow max-count "
        "skip count left-right left-only right-only cherry cherry-pick cherry-mark boundary "
        "simplify-by-decoration full-history walk-reflogs relative-date abbrev-commit "
        "no-abbrev-commit parents children notes no-notes log-size source no-walk "
        "ancestry-path".split()
    ),
)
_GIT_OPTIONS = {
    "status": _options(
        "sbuzv",
        "",
        "short branch show-stash porcelain long verbose untracked-files ignored ignore-submodules "
        "ahead-behind no-ahead-behind renames no-renames find-renames column no-column null",
    ),
    "diff": _GIT_CHANGES,
    "log": _GIT_HISTORY,
    "show": _GIT_HISTORY,
    "rev-list": _GIT_HISTORY,
    "reflog": _GIT_HISTORY,
    "shortlog": _Options(
        _GIT_HISTORY.short + "sec", "n", _GIT_HISTORY.long | {"summary", "numbered", "email"}
    ),
    "ls-files": _options(
        "cdmistuvzfk",
        "x",
        "cached deleted modified others ignored stage unmerged killed exclude exclude-standard "
        "directory no-empty-directory error-unmatch full-name recurse-submodules abbrev "
        "deduplicate format eol",
    ),
    "blame": _options(
        "lsewfnptcbkMC",
        "L",
        "porcelain line-porcelain incremental show-stats show-name show-number show-email root "
        "date since reverse first-parent abbrev color-lines color-by-age ignore-rev",
    ),
    "grep": _options(
        "niIlLcwvhHEGFPpWoqzar",
        "eABCm",
        "count line-number files-with-matches name-only files-without-match word-regexp "
        "invert-match ignore-case extended-regexp basic-regexp fixed-strings perl-regexp heading "
        "break cached untracked and or not all-match column show-function function-context "
        "max-depth context after-context before-context only-matching max-count color no-color "
        "full-name exclude-standard no-exclude-standard recurse-submodules recursive quiet null",
    ),
    "ls-tree": _options(
        "drtlz", "", "name-only name-status object-only full-name full-tree abbrev format long"
    ),
    "cat-file": _options("tsep"),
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


def _split(args: list[str], options: _Options | None) -> tuple[list[str], set[str]] | None:
    """(the words that are not options, the names of the options). None when one
    of the options isn't among `options`."""
    words: list[str] = []
    names: set[str] = set()
    i = 0
    while i < len(args):
        arg = args[i]
        i += 1
        if not arg.startswith("-") or arg in ("-", "--"):
            words.append(arg)
        elif options is None:
            names.add(arg.split("=", 1)[0])
        elif arg.startswith("--"):
            name = arg[2:].split("=", 1)[0]
            if name not in options.long:
                return None
            names.add(name)
        else:
            for at, letter in enumerate(arg[1:], 2):
                if letter in options.valued:  # the rest is its value, or the next word
                    names.add(letter)
                    i += at == len(arg)
                    break
                if letter not in options.short and not letter.isdigit():
                    return None
                names.add(letter)
    return [w for w in words if w != "--"], names


def _files_read(sub: Sub, folders: list[str], shell: str) -> list[str] | None:
    """The files and folders a read-only command names, None when it may do more
    than read in the workspace. `folders`: where the shell may be by then."""
    if sub.writes or sub.assigns or sub.first_expands or not sub.words:
        return None
    name, args = sub.words[0], sub.words[1:]
    if shell == "powershell" and any("," in a for a in args):
        return None  # a list: more words than one
    if shell == "powershell" and name.lower() in _POWERSHELL_READ_ONLY | _POWERSHELL_ALIASES:
        name = name.lower()
        files = _powershell_files(args)
    elif name == "git":
        return _git_files(sub, folders)
    elif name in _READ_ONLY:
        files = _program_files(name, args, sub.unquoted_glob)
    else:
        return None
    if files is None or (name in _CHANGES_FOLDER and (len(args) != 1 or args[0][:1] in "-+")):
        return None  # `cd` alone goes to the user's home
    if name in _NO_PATHS and not sub.unquoted_glob:
        files = []  # its words are not paths
    files = [*files, *sub.reads]
    if sub.unquoted_glob and any(_ABOVE.search(f) for f in files):
        return None  # .* can be the folder above
    if any(_outside(f, folder) for f in files for folder in folders):
        return None
    return files


def _powershell_files(args: list[str]) -> list[str] | None:
    files = []
    for arg in args:
        if arg.startswith("-"):
            if ":" not in arg:
                continue  # -Recurse; the value of -Path is the next word
            arg = arg.split(":", 1)[1]  # -Path:file
        if ":" in arg:  # another drive, HKCU:\…, FileSystem::C:\…
            return None
        files.append(arg)
    return files


def _program_files(name: str, args: list[str], glob: bool) -> list[str] | None:
    if glob and name in _NO_GLOB:
        return None
    if name == "find":
        if any(re.match(r"-\D", a) and a not in _FIND_TESTS for a in args):  # -mtime -1
            return None
        return [a for a in args if not a.startswith("-")]
    if name == "printf":  # -v sets a variable, PATH for example
        return None if args and args[0].startswith("-") else args
    if (split := _split(args, _OPTIONS.get(name))) is None:
        return None
    words, options = split
    if name in ("less", "more") and any(w.startswith("+") for w in words):
        return None
    if name == "uniq" and len(words) > 1:
        return None  # the second one is where it writes
    if name == "date" and any(not w.startswith("+") for w in words):
        return None  # sets the clock
    if name in _SEARCHES and not options & {"e", "regexp", "files", "type-list"}:
        return words[1:]  # the first is the pattern
    return words


def is_read_only(sub: Sub, cwd: str = ".", shell: str = "bash") -> bool:
    return _files_read(sub, [cwd], shell) is not None


def _git_files(sub: Sub, folders: list[str]) -> list[str] | None:
    words = sub.words[1:]
    chosen: list[str] = []  # by -C
    i = 0
    while i < len(words) and words[i].startswith("-"):
        flag = words[i]
        if flag in ("--no-pager", "--no-optional-locks", "-P"):
            i += 1
            continue
        if flag == "-C" and i + 1 < len(words):
            if any(_outside(words[i + 1], f) for f in folders):
                return None
            folders = [posixpath.join(f, words[i + 1]) for f in folders]
            chosen.append(words[i + 1])
            i += 2
            continue
        return None  # -c, --exec-path, --git-dir…: can run or redirect anything
    if i >= len(words) or words[i] not in _GIT_READ or sub.unquoted_glob:
        return None
    name, rest = words[i], words[i + 1 :]
    if name == "branch":
        return chosen if all(w in _GIT_LISTING_FLAGS for w in rest) else None
    if name == "tag":
        return chosen if all(w in ("-l", "--list", "-n") for w in rest) else None
    if name == "remote":
        return chosen if all(w in ("-v", "--verbose") for w in rest) else None
    if (split := _split(rest, _GIT_OPTIONS.get(name))) is None:
        return None
    if name == "reflog" and split[0][:1] not in ([], ["show"]):
        return None  # expire and delete throw away what Git keeps for a mistake
    if any(_outside(p, f) for p in split[0] for f in folders):
        return None
    return chosen  # Git doesn't follow a link that it is asked about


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


def _allowed(sub: Sub, rules: list[str]) -> bool:
    if sub.writes or any(_outside(r, ".") for r in sub.reads):
        return False  # a rule names the command, not the file its output replaces
    return any(matches(rule, sub) for rule in rules)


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
class Look:
    """What only the computer can tell about a command that seems to read only:
    whether one of `paths`, seen from one of `folders`, is a link that leads out
    of the workspace, and whether a repository's settings make Git start a program."""

    folders: list[str]
    paths: list[str]
    git: bool


@dataclass
class Decision:
    action: str  # allow | ask | deny
    reason: str
    suggestions: list[str] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)
    look: Look | None = None  # with "allow": ask the computer before it runs


# after one of these nobody can say where the shell is
_MOVES = _CHANGES_FOLDER | {"pushd", "popd", "source", ".", "eval", "builtin", "command"}
_MAX_FOLDERS = 8


def _read_only_parts(subs: list[Sub], cwd: str, shell: str) -> tuple[list[bool], Look | None]:
    """Which parts only read, and what is left to look up for them. A `cd` counts
    for the parts after it, and it can also have failed."""
    read_only: list[bool] = []
    look = Look([cwd], [], False)
    lost = False
    for sub in subs:
        files = None if lost else _files_read(sub, look.folders, shell)
        read_only.append(files is not None)
        moves = bool(sub.words) and sub.words[0].lower() in _MOVES
        if files is None:
            lost = lost or moves
            continue
        look.git = look.git or sub.words[0] == "git"
        look.paths += [f for f in files if f not in look.paths]
        if moves:
            there = [posixpath.normpath(posixpath.join(f, files[0])) for f in look.folders]
            look.folders += [f for f in dict.fromkeys(there) if f not in look.folders]
            lost = len(look.folders) > _MAX_FOLDERS
    return read_only, look if look.paths or look.git else None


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
        subs = parse(command, shell)
    except Unparseable as exc:
        if mode == "plan":
            return Decision("deny", f"Plan mode runs read-only commands only ({exc})")
        return Decision("ask", f"This command needs your approval ({exc})")
    parts = [s.text.replace(_SUBST, "$(…)") for s in subs]
    for sub in subs:
        for rule in deny:
            if matches(rule, sub):
                return Decision("deny", f"Blocked by your rule: {rule}", parts=parts)
    read_only, look = _read_only_parts(subs, cwd, shell)
    if mode == "plan":
        if background or not all(read_only):
            return Decision("deny", "Plan mode runs read-only commands only", parts=parts)
        return Decision("allow", "read-only", parts=parts, look=look)
    pending = [
        s for s, reads in zip(subs, read_only, strict=True) if not reads and not _allowed(s, allow)
    ]
    if not pending:
        return Decision("allow", "read-only or allowed by your rules", parts=parts, look=look)
    suggestions: list[str] = []
    for sub in pending:
        rule = suggest(sub)
        if sub.writes:
            continue  # no rule covers where its output goes
        if rule not in suggestions and valid_rule(rule):
            suggestions.append(rule)
    return Decision("ask", "This command needs your approval", suggestions, parts)
