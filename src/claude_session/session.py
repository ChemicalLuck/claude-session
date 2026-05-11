from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from claude_session.git import GitClient
from claude_session.tmux import TmuxClient


@dataclass(frozen=True)
class BranchStatus:
    name: str
    remote: bool
    local: bool
    worktree: bool
    window: bool


class WorktreeOrchestrator:
    """Coordinate git and tmux to open branches as worktrees in tmux windows."""

    def __init__(self, git: GitClient, tmux: TmuxClient, repo: Path) -> None:
        self._git = git
        self._tmux = tmux
        self._repo = repo

    @property
    def worktrees_dir(self) -> Path:
        return self._repo / ".claude" / "worktrees"

    def list_worktrees(self) -> list[str]:
        """Return sorted names of existing worktree directories (no side effects)."""
        if not self.worktrees_dir.exists():
            return []
        return sorted(e.name for e in self.worktrees_dir.iterdir() if e.is_dir())

    def list_branch_statuses(self) -> list[BranchStatus]:
        local = set(self._git.local_branches(self._repo))
        remote = self._git.remote_branch_names(self._repo)
        worktrees = set(self.list_worktrees())
        windows = self._tmux.open_window_names()
        return [
            BranchStatus(
                name=name,
                remote=name in remote,
                local=name in local,
                worktree=name in worktrees,
                window=name in windows,
            )
            for name in sorted(local | remote | worktrees)
        ]

    def remove_branches(
        self, branches: list[str], *, force: bool = False, keep_branch: bool = False
    ) -> None:
        for branch in branches:
            worktree = self.worktrees_dir / branch
            session = f"{self._repo.name}-{branch}"
            window = self._tmux.find_window_by_name(branch)
            if window:
                self._tmux.kill_window(window)
            elif self._tmux.session_exists(session):
                self._tmux.kill_session(session)
            if worktree.exists():
                self._git.remove_worktree(self._repo, worktree, force=force)
            if not keep_branch and self._git.branch_exists(self._repo, branch):
                self._git.delete_branch(self._repo, branch, force=force)

    def open_branches(self, branches: list[str], symlinks: list[str]) -> None:
        """Ensure each branch has a worktree and open it in tmux."""
        in_tmux = self._tmux.in_session()
        attach_target: str | None = None
        for branch in branches:
            worktree = self.worktrees_dir / branch
            self._ensure_worktree(branch, worktree, symlinks)
            if in_tmux:
                self._open_inside_tmux(branch, worktree)
            else:
                target = self._open_outside_tmux(branch, worktree)
                if not attach_target:
                    attach_target = target
        if attach_target:
            self._tmux.attach_session(attach_target)

    def _ensure_worktree(self, branch: str, worktree: Path, symlinks: list[str]) -> None:
        if worktree.exists():
            return
        create = not self._git.branch_exists(self._repo, branch)
        self._git.add_worktree(self._repo, worktree, branch, create=create)
        for d in symlinks:
            (worktree / d).symlink_to(self._repo / d)

    def _open_inside_tmux(self, branch: str, worktree: Path) -> None:
        existing = self._tmux.find_window_by_name(branch)
        if existing:
            self._tmux.switch_to(existing)
            return
        window = self._tmux.new_window(branch, worktree)
        self._tmux.setup_panes(window, worktree)

    def _open_outside_tmux(self, branch: str, worktree: Path) -> str:
        session = f"{self._repo.name}-{branch}"
        if self._tmux.session_exists(session):
            return session
        window = self._tmux.new_session(session, branch, worktree)
        self._tmux.setup_panes(window, worktree)
        return session
