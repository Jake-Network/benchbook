"""Which repository a report's out-of-scope findings belong to (docs/code-findings.md, "Which reports are recorded").

A path is a file of the project's repository when, symlinks resolved, the nearest working tree holding it has the
git common dir of the project's repository. A linked worktree of it does; a repository nested in it, a folder a
symlink leads to and a new repository made where a worktree used to be do not, whatever their paths look like. The
tag of such a path is the resolved path relative to that working tree, so the tag names the file the check
approved.

The scope is taken when the hook queues a report, from the config.toml the project came from, and kept with the
queued report: a replay after the configuration changed checks against the repository the project was chosen from.
Standard library only: the hook entry builds it.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..code.findings import Finding


def working_tree(path: Path) -> Path | None:
    """The nearest directory holding path, symlinks resolved, that has a .git directory or file."""
    real = path.resolve()
    for d in (real, *real.parents):
        if (d / ".git").exists():
            return d
    return None


def common_dir(tree: Path) -> Path | None:
    """The git common dir of a working tree: its .git directory, or for a linked worktree the one its .git file and
    commondir lead to. Read from the file system, without running git."""
    dot = tree / ".git"
    try:
        if dot.is_dir():
            gd = dot
        else:
            line = dot.read_text(encoding="utf-8").strip()
            if not line.startswith("gitdir:"):
                return None
            gd = tree / line[len("gitdir:"):].strip()
        pointer = gd / "commondir"
        return (gd / pointer.read_text(encoding="utf-8").strip()).resolve() if pointer.is_file() else gd.resolve()
    except OSError:
        return None


class Scope:
    """common: the git common dir of the project's repository. root: the working tree relative paths are read from
    (the one the session is in, when it is the repository's). session: the session's folder, resolved, when it lies
    in that working tree (relative paths may be written from it)."""

    def __init__(self, common: Path, root: Path, session: Path | None) -> None:
        self.common, self.root, self.session = common, root, session
        self._trees: dict[Path, bool] = {}

    def to_dict(self) -> dict[str, str | None]:
        return {"common": str(self.common), "root": str(self.root),
                "session": str(self.session) if self.session is not None else None}

    @classmethod
    def from_dict(cls, d: Any) -> Scope | None:
        if not isinstance(d, dict) or not isinstance(d.get("common"), str) or not isinstance(d.get("root"), str):
            return None
        session = d.get("session")
        return cls(Path(d["common"]), Path(d["root"]), Path(session) if isinstance(session, str) else None)

    def tag(self, path: Path) -> str | None:
        """path relative to the working tree of the repository holding it, symlinks resolved; None when no working
        tree of the repository holds it."""
        tree = working_tree(path)
        if tree is None:
            return None
        if tree not in self._trees:
            self._trees[tree] = common_dir(tree) == self.common
        if not self._trees[tree]:
            return None
        rel = path.resolve().relative_to(tree).as_posix()
        return None if rel == "." else rel

    def edited(self, paths: Iterable[str]) -> bool:
        """Whether a successful edit (the transcript's Edit or Write, absolute paths) changed a file of the
        repository outside .git. Any file counts, a bare name too: an edit names the file it changed."""
        return any(p.startswith("/") and (tag := self.tag(Path(p))) is not None and tag.split("/", 1)[0] != ".git"
                   for p in paths)

    def locate(self, found: list[Finding]) -> tuple[list[Finding], bool]:
        """found with each finding's paths tagged as the files they name in the repository, and whether one of them
        is a file of it that counts as the report being about the repository: an absolute path, or a relative one
        with a directory part (a bare name like README.md can be another repository's file; a folder like docs/ is in
        almost every repository). An absolute path outside the repository gets no tag; a relative path naming nothing
        of it keeps the tag it was written with (it may name a file to create)."""
        from ..code.findings import MAX_PATHS

        out: list[Finding] = []
        counts = False
        for f in found:
            tags: list[str] = []
            for rel, absolute in f.written:
                if absolute:
                    tag = self.tag(Path(absolute))
                    if tag is None:
                        continue
                    if absolute.endswith("/"):
                        tag += "/"
                    else:
                        counts = counts or Path(absolute).is_file()
                    tags.append(tag)
                else:
                    tag, is_file = self._relative(rel)
                    counts = counts or (is_file and "/" in rel)
                    tags.append(tag)
            out.append(replace(f, paths=tuple(dict.fromkeys(tags))[:MAX_PATHS]))
        return out, counts

    def _relative(self, rel: str) -> tuple[str, bool]:
        """(tag, whether it is a file of the repository) for a path written relative: read from the working tree,
        else from the session's folder, whichever has it as a file of the repository (then as anything of it)."""
        bases = [self.root, *([self.session] if self.session is not None and self.session != self.root else [])]
        for want_file in (True, False):
            for base in bases:
                p = base / rel
                if (p.is_file() if want_file else p.exists()) and (tag := self.tag(p)) is not None:
                    return tag + ("/" if rel.endswith("/") and not tag.endswith("/") else ""), want_file
        return rel, False


def scope_of(cwd: Path, config_path: Path | None) -> Scope | None:
    """The scope of a session started in cwd whose project came from config_path: the repository holding that
    config.toml (or the session's own without one, or with one outside any repository), read from the session's
    working tree when that is the repository's. None outside a git repository."""
    session_tree = working_tree(cwd)
    project_tree = (working_tree(config_path.parent) if config_path is not None else None) or session_tree
    common = common_dir(project_tree) if project_tree is not None else None
    if project_tree is None or common is None:
        return None
    if session_tree is not None and common_dir(session_tree) == common:
        return Scope(common, session_tree, cwd.resolve())
    return Scope(common, project_tree, None)
