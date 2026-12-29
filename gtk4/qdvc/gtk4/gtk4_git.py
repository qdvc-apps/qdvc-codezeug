"""A workspace's Git repository: runs git commands on a worker thread and
keeps the status that the Source Control view, the explorer, the status bar
and the history panel show.

Every command goes through qdvc.gitcore.command, which only allows local
operations (no fetch, pull, push, clone or remotes). In the Flatpak, git is
the copy bundled in the app (built without network support) unless
Preferences › Git asks for the host's, which needs the same
org.freedesktop.Flatpak permission as the terminal and is useful for commit
signing and hooks that need the host's tools.

The status refreshes a moment after a change: a save, a change the
explorer sees, a write to the .git folder, or the window getting the
focus. ``git status`` runs with GIT_OPTIONAL_LOCKS=0, so it never writes
the index and so never triggers another refresh.
"""

from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass

from gi.repository import Gio, GLib, GObject

from .. import gitcore as G
from ..platform_utils import in_flatpak
from .gtk4_util import Debouncer


@dataclass
class Result:
    returncode: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def message(self) -> str:
        text = (self.err or self.out).strip()
        return text or f"git exited with status {self.returncode}"


class GitRepo(GObject.Object):
    __gsignals__ = {
        "changed": (GObject.SignalFlags.RUN_FIRST, None, ()),        # status (or availability) changed
        "head-changed": (GObject.SignalFlags.RUN_FIRST, None, ()),   # HEAD moved (a commit)
    }

    def __init__(self, ws):
        super().__init__()
        self.ws = ws
        self.window = ws.window
        self.top: str | None = None          # repository root
        self.gitdir: str | None = None
        self.status: G.Status | None = None
        self.error: str | None = None        # why there is no repository (or no git)
        self.detected = False
        self._monitor = None
        self._monitor_handler = 0
        self._refresh = Debouncer(350, self.refresh_now)
        self._busy = False
        self._again = False
        self._last_oid = None
        self._closed = False
        if ws.root:
            self.detect()

    # ------------------------------------------------------------------ running git

    def _use_host(self) -> bool:
        return in_flatpak() and self.window.config.get("git_location") == "host"

    def _env(self) -> dict:
        env = dict(os.environ)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env.pop("GIT_DIR", None)
        env.pop("GIT_WORK_TREE", None)
        if in_flatpak() and not self._use_host():
            # Inside the sandbox XDG_CONFIG_HOME points at the app's own folder,
            # so git wouldn't read ~/.config/git/config (~/.gitconfig is fine).
            env["XDG_CONFIG_HOME"] = os.environ.get("HOST_XDG_CONFIG_HOME") or \
                os.path.join(os.path.expanduser("~"), ".config")
        return env

    def argv(self, args: list[str], cwd: str) -> list[str]:
        cmd = G.command(args)
        if self._use_host():
            return ["flatpak-spawn", "--host", "--watch-bus", f"--directory={cwd}",
                    "--env=GIT_TERMINAL_PROMPT=0", *cmd]
        return cmd

    def run(self, args: list[str], callback=None, input_text: str | None = None, cwd: str | None = None,
            ok_codes=(0,), optional_locks: bool = True) -> None:
        """Run git asynchronously; ``callback(Result)`` on the main loop."""
        cwd = cwd or self.top or self.ws.root
        try:
            argv = self.argv(args, cwd)
        except G.ForbiddenCommand as e:
            if callback:
                callback(Result(1, "", str(e)))
            return
        env = self._env()
        if not optional_locks:
            env["GIT_OPTIONAL_LOCKS"] = "0"

        def work():
            try:
                p = subprocess.run(argv, cwd=cwd, env=env, input=(input_text or "").encode("utf-8"),
                                   capture_output=True, timeout=120)
                res = Result(0 if p.returncode in ok_codes else p.returncode,
                             p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace"))
            except FileNotFoundError:
                res = Result(127, "", "git isn't installed" + (" on the host" if self._use_host() else ""))
            except subprocess.TimeoutExpired:
                res = Result(124, "", "git took too long and was stopped")
            except OSError as e:
                res = Result(1, "", str(e))

            def deliver():
                if callback and not self._closed:
                    callback(res)
                return False
            GLib.idle_add(deliver)

        threading.Thread(target=work, name="cz-git", daemon=True).start()

    # ------------------------------------------------------------------ the repository

    def detect(self) -> None:
        def got(res: Result):
            self.detected = True
            if not res.ok:
                self.top = self.gitdir = None
                msg = res.message()
                self.error = msg if "not a git repository" not in msg.lower() else None
                self.status = None
                self.emit("changed")
                return
            lines = res.out.strip().split("\n")
            self.top = os.path.abspath(lines[0]) if lines else None
            gd = lines[1] if len(lines) > 1 else ".git"
            self.gitdir = gd if os.path.isabs(gd) else os.path.join(self.ws.root, gd)
            self.error = None
            self._watch()
            self.refresh_now()
        self.run(["rev-parse", "--show-toplevel", "--git-dir"], got, cwd=self.ws.root)

    @property
    def is_repo(self) -> bool:
        return self.top is not None

    def _watch(self) -> None:
        if self._monitor is not None or not self.gitdir:
            return
        try:
            self._monitor = Gio.File.new_for_path(self.gitdir).monitor_directory(Gio.FileMonitorFlags.NONE, None)
        except GLib.Error:
            return
        self._monitor_handler = self._monitor.connect("changed", self._on_gitdir_changed)

    def _on_gitdir_changed(self, _mon, f, _other, _event) -> None:
        name = f.get_basename() or ""
        if name.endswith(".lock"):
            return
        self.refresh_soon()

    def refresh_soon(self) -> None:
        if self.is_repo:
            self._refresh()

    def refresh_now(self) -> None:
        if not self.is_repo:
            return
        if self._busy:
            self._again = True
            return
        self._busy = True

        def got(res: Result):
            self._busy = False
            if res.ok:
                self.status = G.parse_status(res.out)
                self.error = None
            else:
                self.error = res.message()
            oid = self.status.oid if self.status else None
            self.emit("changed")
            if oid != self._last_oid:
                self._last_oid = oid
                self.emit("head-changed")
            if self._again:
                self._again = False
                self.refresh_soon()
        self.run(G.status_args(), got, optional_locks=False)

    def init_repository(self, then=None) -> None:
        def done(res: Result):
            if not res.ok:
                self.window.toast(f"Couldn't create a repository: {res.message()}")
            else:
                self.detect()
            if then:
                then(res)
        self.run(["init"], done, cwd=self.ws.root)

    def close(self) -> None:
        self._closed = True
        self._refresh.cancel()
        if self._monitor is not None:
            self._monitor.disconnect(self._monitor_handler)
            self._monitor.cancel()
            self._monitor = None

    # ------------------------------------------------------------------ paths

    def rel(self, path: str) -> str:
        """``path`` relative to the repository root, with "/"."""
        return os.path.relpath(path, self.top).replace(os.sep, "/")

    def abs(self, rel: str) -> str:
        return os.path.join(self.top, *rel.split("/"))

    def decorations(self) -> dict[str, str]:
        """Absolute path → status letter, for the explorer."""
        if not self.status or not self.top:
            return {}
        return {self.abs(rel): letter for rel, letter in self.status.decorations().items()}

    # ------------------------------------------------------------------ operations

    def _after(self, what: str, then=None):
        def done(res: Result):
            if not res.ok:
                self.window.show_error(f"Git: {what} failed", res.message())
            self.refresh_now()
            if then:
                then(res)
        return done

    def stage(self, rels: list[str], then=None) -> None:
        self.run(G.stage_args(rels), self._after("staging", then))

    def stage_all(self, then=None) -> None:
        self.run(G.stage_all_args(), self._after("staging", then))

    def unstage(self, rels: list[str], then=None) -> None:
        self.run(G.unstage_args(rels), self._after("unstaging", then))

    def unstage_all(self, then=None) -> None:
        self.run(G.unstage_all_args(), self._after("unstaging", then))

    def discard(self, rels: list[str], then=None) -> None:
        self.run(G.discard_args(rels), self._after("discarding changes", then))

    def commit(self, message: str, amend: bool = False, then=None) -> None:
        def done(res: Result):
            if res.ok:
                self.refresh_now()
            if then:
                then(res)
        self.run(G.commit_args(amend=amend, message=bool(message.strip())), done, input_text=message)

    def log(self, callback, path: str | None = None, n: int = 200) -> None:
        def done(res: Result):
            callback(G.parse_log(res.out) if res.ok else [], None if res.ok else res.message())
        self.run(G.log_args(n, self.rel(path) if path else None), done)

    def diff(self, rel: str, staged: bool, untracked: bool, callback) -> None:
        args = G.untracked_diff_args(rel) if untracked else G.diff_args(rel, staged)
        self.run(args, callback, ok_codes=(0, 1))

    def show(self, rev: str, callback, path: str | None = None) -> None:
        self.run(G.show_args(rev, self.rel(path) if path else None), callback)

    def last_message(self, callback) -> None:
        self.run(G.head_message_args(), lambda res: callback(res.out.strip() if res.ok else ""))
