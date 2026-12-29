"""The window's session: which folders are open, and in each, which files
are open in which editor group. Stored in the config (key ``session``) as
plain dicts and lists of strings, and read back defensively: a hand-edited
or stale session never stops the app from starting."""

from __future__ import annotations

from dataclasses import dataclass, field


def _int(v, default: int = 0, lo: int = 0, hi: int = 1 << 30) -> int:
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


@dataclass
class FileState:
    path: str
    line: int = 0          # 0-based cursor line
    col: int = 0
    pinned: bool = True


@dataclass
class GroupState:
    files: list[FileState] = field(default_factory=list)
    active: int = 0


@dataclass
class WorkspaceState:
    root: str | None                       # None: loose files with no folder
    groups: list[GroupState] = field(default_factory=list)
    active_group: int = 0
    sidebar: str = "explorer"             # explorer | search | scm
    expanded: list[str] = field(default_factory=list)   # folders open in the explorer, relative


@dataclass
class SessionState:
    workspaces: list[WorkspaceState] = field(default_factory=list)
    active: int = 0

    def to_plain(self) -> dict:
        ws = []
        for w in self.workspaces:
            groups = []
            for g in w.groups:
                groups.append({
                    "active": g.active,
                    "files": [{"path": f.path, "line": f.line, "col": f.col} for f in g.files],
                })
            entry = {"root": w.root or "", "active_group": w.active_group, "sidebar": w.sidebar,
                     "groups": groups}
            if w.expanded:
                entry["expanded"] = list(w.expanded)
            ws.append(entry)
        return {"active": self.active, "workspaces": ws}

    @classmethod
    def from_plain(cls, data) -> "SessionState":
        out = cls()
        if not isinstance(data, dict):
            return out
        for w in data.get("workspaces") or []:
            if not isinstance(w, dict):
                continue
            root = w.get("root")
            root = root if isinstance(root, str) and root else None
            groups = []
            for g in w.get("groups") or []:
                if not isinstance(g, dict):
                    continue
                files = []
                for f in g.get("files") or []:
                    if isinstance(f, dict) and isinstance(f.get("path"), str) and f["path"]:
                        files.append(FileState(f["path"], _int(f.get("line")), _int(f.get("col"))))
                    elif isinstance(f, str) and f:
                        files.append(FileState(f))
                groups.append(GroupState(files, _int(g.get("active"), 0, 0, max(0, len(files) - 1))))
            sidebar = w.get("sidebar") if w.get("sidebar") in ("explorer", "search", "scm") else "explorer"
            expanded = [x for x in (w.get("expanded") or []) if isinstance(x, str)]
            out.workspaces.append(WorkspaceState(root, groups,
                                                 _int(w.get("active_group"), 0, 0, max(0, len(groups) - 1)),
                                                 sidebar, expanded))
        out.active = _int(data.get("active"), 0, 0, max(0, len(out.workspaces) - 1))
        return out
