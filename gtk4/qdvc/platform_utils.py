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
# a real host device. Not every host has `script` (some distributions package
# it separately from util-linux), so without it HOST_RELAY does the same in
# the host's python3. With neither, the shell starts directly.
#
# The relay's code arrives as the script's $1 (terminal_command passes it as
# an argument), so it needs no quoting inside the shell text.
HOST_SHELL_SCRIPT = (
    's=$(getent passwd "$(id -un)" | cut -d: -f7); '
    '[ -x "$s" ] || s=${SHELL:-/bin/sh}; '
    'if command -v script >/dev/null 2>&1; then '
    'SHELL=/bin/sh exec script -qfc "exec env SHELL=\'$s\' \'$s\' -l" /dev/null; '
    'fi; '
    'if [ -n "$1" ] && command -v python3 >/dev/null 2>&1; then '
    'exec python3 -c "$1" "$s"; '
    'fi; '
    'exec "$s" -l'
)

# What `script -qfc` does, for hosts without it: open a terminal on the host,
# start the login shell (argv[1]) on it as its controlling terminal, and copy
# bytes between it and our own terminal (stdin/stdout), in raw mode, passing
# the window size on at the start and on every SIGWINCH. Written for any
# python3 a host might have (3.6 and later), with the standard library only.
HOST_RELAY = r'''
import errno, fcntl, os, select, signal, struct, sys, termios
shell = sys.argv[1] if len(sys.argv) > 1 else "/bin/sh"
def size(src, dst):
    try:
        fcntl.ioctl(dst, termios.TIOCSWINSZ, fcntl.ioctl(src, termios.TIOCGWINSZ, struct.pack("HHHH", 0, 0, 0, 0)))
    except OSError:
        pass
master, slave = os.openpty()
try:
    saved = termios.tcgetattr(0)
    termios.tcsetattr(slave, termios.TCSANOW, saved)
except termios.error:
    saved = None
size(0, slave)
pid = os.fork()
if pid == 0:
    os.close(master)
    os.setsid()
    fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
    for fd in (0, 1, 2):
        os.dup2(slave, fd)
    if slave > 2:
        os.close(slave)
    os.environ["SHELL"] = shell
    try:
        os.execv(shell, [shell, "-l"])
    finally:
        os._exit(127)
os.close(slave)
signal.signal(signal.SIGWINCH, lambda *_a: size(0, master))
if saved is not None:
    raw = termios.tcgetattr(0)
    raw[0] &= ~(termios.BRKINT | termios.ICRNL | termios.INPCK | termios.ISTRIP | termios.IXON)
    raw[1] &= ~termios.OPOST
    raw[2] = (raw[2] & ~(termios.CSIZE | termios.PARENB)) | termios.CS8
    raw[3] &= ~(termios.ECHO | termios.ICANON | termios.IEXTEN | termios.ISIG)
    raw[6][termios.VMIN] = 1
    raw[6][termios.VTIME] = 0
    termios.tcsetattr(0, termios.TCSANOW, raw)      # not TCSAFLUSH: keep what was typed ahead
def write_all(fd, data):
    while data:
        data = data[os.write(fd, data):]
try:
    open_in = True
    while True:
        try:
            ready = select.select([master, 0] if open_in else [master], [], [])[0]
        except InterruptedError:
            continue
        if master in ready:
            try:
                data = os.read(master, 65536)
            except OSError as e:
                if e.errno == errno.EINTR:
                    continue
                break                       # EIO: the shell and its children have gone
            if not data:
                break
            write_all(1, data)
        if 0 in ready:
            try:
                data = os.read(0, 65536)
            except OSError as e:
                if e.errno == errno.EINTR:
                    continue
                break                       # our terminal closed
            if data:
                write_all(master, data)
            else:
                open_in = False
finally:
    if saved is not None:
        try:
            termios.tcsetattr(0, termios.TCSADRAIN, saved)
        except termios.error:
            pass
status = os.waitpid(pid, 0)[1]
sys.exit(os.WEXITSTATUS(status) if os.WIFEXITED(status) else 128 + os.WTERMSIG(status))
'''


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
        return argv + ["/bin/sh", "-c", HOST_SHELL_SCRIPT, "sh", HOST_RELAY]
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
