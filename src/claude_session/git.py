from __future__ import annotations

from pathlib import Path

from claude_session.runner import ProcessRunner


class GitClient:
    """All git subprocess calls behind a typed interface."""

    def __init__(self, runner: ProcessRunner) -> None:
        self._runner = runner

    def main_worktree(self) -> Path | None:
        """Return the path of the primary worktree, or None if not in a git repo."""
        result = self._runner.run(["git", "worktree", "list", "--porcelain"])
        for line in result.stdout.splitlines():
            if line.startswith("worktree "):
                return Path(line[9:])
        return None

    def branch_exists(self, repo: Path, branch: str) -> bool:
        """Return True if the branch already exists locally."""
        return (
            self._runner.returncode([
                "git", "-C", str(repo),
                "show-ref", "--verify", "--quiet", f"refs/heads/{branch}",
            ])
            == 0
        )

    def add_worktree(
        self,
        repo: Path,
        worktree: Path,
        branch: str,
        *,
        create: bool,
    ) -> None:
        """Add a git worktree. create=True uses -b (new branch); False attaches to existing."""
        if create:
            self._runner.run(
                ["git", "-C", str(repo), "worktree", "add", "-b", branch, str(worktree)],
                check=True,
            )
        else:
            self._runner.run(
                ["git", "-C", str(repo), "worktree", "add", str(worktree), branch],
                check=True,
            )

    def local_branches(self, repo: Path) -> list[str]:
        result = self._runner.run(["git", "-C", str(repo), "branch", "--format=%(refname:short)"])
        return [b for b in result.stdout.splitlines() if b]

    def remote_branch_names(self, repo: Path) -> set[str]:
        """Branch names (without remote prefix) present on any remote."""
        result = self._runner.run(
            ["git", "-C", str(repo), "branch", "-r", "--format=%(refname:short)"]
        )
        names: set[str] = set()
        for ref in result.stdout.splitlines():
            _, _, name = ref.partition("/")  # "origin/feat" → "feat"
            if name and not name.startswith("HEAD"):
                names.add(name)
        return names

    def remove_worktree(self, repo: Path, worktree: Path, *, force: bool = False) -> None:
        cmd = ["git", "-C", str(repo), "worktree", "remove", str(worktree)]
        if force:
            cmd.append("--force")
        self._runner.run(cmd, check=True)

    def delete_branch(self, repo: Path, branch: str, *, force: bool = False) -> None:
        flag = "-D" if force else "-d"
        self._runner.run(["git", "-C", str(repo), "branch", flag, branch], check=True)
