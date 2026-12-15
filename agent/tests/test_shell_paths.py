"""Windows paths in the terminal runner, checked on every platform (ADR-049).

The live test on the owner's PC found every command flagged "left the
folder": the workspace root is stored with the `\\\\?\\` long-path prefix
while Git Bash reports `C:/Users/...`.
"""

from pathlib import PureWindowsPath

from lycosa_agent.workspace.shell import _relative_cwd, _strip_verbatim

ROOT = PureWindowsPath(r"\\?\C:\Users\abdul\Documents\lycosa-lab")


def test_the_verbatim_prefix_is_dropped():
    assert _strip_verbatim(r"\\?\C:\Users\a") == r"C:\Users\a"
    assert _strip_verbatim(r"\\?\UNC\server\share\x") == r"\\server\share\x"
    assert _strip_verbatim(r"C:\Users\a") == r"C:\Users\a"


def test_git_bash_at_the_root_is_not_outside():
    assert _relative_cwd(ROOT, "C:/Users/abdul/Documents/lycosa-lab\n", PureWindowsPath) == (
        ".",
        False,
    )


def test_case_and_slashes_do_not_matter_on_windows():
    assert _relative_cwd(ROOT, r"c:\users\ABDUL\Documents\lycosa-lab\src", PureWindowsPath) == (
        "src",
        False,
    )


def test_a_subfolder_is_kept():
    assert _relative_cwd(ROOT, "C:/Users/abdul/Documents/lycosa-lab/web/app", PureWindowsPath) == (
        "web/app",
        False,
    )


def test_outside_is_still_reset():
    assert _relative_cwd(ROOT, "C:/Users/abdul/Documents", PureWindowsPath) == (".", True)
    assert _relative_cwd(ROOT, "C:/Users/abdul/Documents/lycosa-lab2", PureWindowsPath) == (
        ".",
        True,
    )
