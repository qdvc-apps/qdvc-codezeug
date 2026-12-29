"""Where the app is running, and how to start a shell for the terminal
panel (spec §11)."""

from __future__ import annotations

import os
import pwd
import shlex


def in_flatpak() -> bool:
    return os.path.exists("/.flatpak-info")


def login_shell() -> str:
    """The user's shell in the current environment."""
    sh = os.environ.get("SHELL")
    if sh and os.path.exists(sh):
        return sh
    try:
        sh = pwd.getpwuid(os.getuid()).pw_shell
        if sh and os.path.exists(sh):
            return sh
    except KeyError:
        pass
    for sh in ("/bin/bash", "/usr/bin/bash", "/bin/sh"):
        if os.path.exists(sh):
            return sh
    return "/bin/sh"


# Run on the host by flatpak-spawn: start the user's login shell from the
# host's password database (the sandbox's SHELL says nothing about the host),
# inside `script` when the host has it.
#
# Why `script`: bubblewrap gives the sandbox its own devpts instance, so the
# terminal device VTE opens in the sandbox has no name on the host. A shell
# started on the host with that device as its terminal works, but anything
# that calls ttyname() fails: `tty` prints "ttyname error: No such device"
# (from a profile's GPG_TTY=$(tty), for example) and `mesg` likewise.
# `script` (util-linux, or BusyBox) allocates a terminal on the host and
# relays to ours, passing window-size changes on, so the shell's terminal is
# a real host device. Without `script`, the shell starts directly.
HOST_SHELL_SCRIPT = (
    's=$(getent passwd "$(id -un)" | cut -d: -f7); '
    '[ -x "$s" ] || s=${SHELL:-/bin/sh}; '
    'if command -v script >/dev/null 2>&1; then '
    'SHELL=/bin/sh exec script -qfc "exec env SHELL=\'$s\' \'$s\' -l" /dev/null; '
    'fi; '
    'exec "$s" -l'
)


def terminal_command(cwd: str, location: str = "host", custom: str = "",
                     flatpak: bool | None = None) -> list[str]:
    """argv for a terminal in ``cwd``.

    Outside the Flatpak, the user's login shell (or ``custom``). Inside it,
    with ``location == "host"``, the shell runs on the host through
    ``flatpak-spawn --host`` (which needs the manifest's
    ``--talk-name=org.freedesktop.Flatpak``), so the user's own tools are
    there; with ``"sandbox"`` it runs inside the sandbox, where only the
    GNOME runtime's tools exist.
    """
    flatpak = in_flatpak() if flatpak is None else flatpak
    custom_argv = shlex.split(custom) if custom.strip() else []
    if flatpak and location == "host":
        argv = ["flatpak-spawn", "--host", "--watch-bus", f"--directory={cwd}",
                "--env=TERM=xterm-256color", "--env=COLORTERM=truecolor",
                "--env=TERM_PROGRAM=qdvc-codezeug"]
        if custom_argv:
            return argv + custom_argv
        return argv + ["/bin/sh", "-c", HOST_SHELL_SCRIPT]
    if custom_argv:
        return custom_argv
    return [login_shell(), "-l"]


def terminal_env() -> list[str]:
    """Environment for a terminal started directly (not through flatpak-spawn)."""
    env = dict(os.environ)
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    env["TERM_PROGRAM"] = "qdvc-codezeug"
    return [f"{k}={v}" for k, v in env.items()]
