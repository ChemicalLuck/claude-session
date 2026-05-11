from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

_KNOWN_SUBCOMMANDS = {"list", "ls", "open"}


def repo_root() -> Path | None:
    result = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
    )
    for line in result.stdout.splitlines():
        if line.startswith("worktree "):
            return Path(line[9:])
    return None


def ensure_worktree(branch: str, repo: Path, worktree: Path, symlinks: list[str]) -> None:
    if worktree.exists():
        return
    branch_exists = subprocess.run(
        ["git", "-C", str(repo), "show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
        capture_output=True,
    ).returncode == 0
    if branch_exists:
        subprocess.run(["git", "-C", str(repo), "worktree", "add", str(worktree), branch], check=True)
    else:
        subprocess.run(["git", "-C", str(repo), "worktree", "add", "-b", branch, str(worktree)], check=True)
    for d in symlinks:
        (worktree / d).symlink_to(repo / d)


def open_panes(win: str, worktree: Path) -> None:
    wt = str(worktree)
    for cmd in [
        ["tmux", "send-keys", "-t", win, "nvim", "Enter"],
        ["tmux", "split-window", "-h", "-t", win, "-c", wt],
        ["tmux", "send-keys", "-t", win, "claude", "Enter"],
        ["tmux", "split-window", "-v", "-t", win, "-c", wt],
        ["tmux", "select-layout", "-t", win, "main-vertical"],
        ["tmux", "resize-pane", "-t", f"{win}.0", "-x", "50%"],
        ["tmux", "resize-pane", "-t", f"{win}.1", "-p", "50"],
        ["tmux", "select-pane", "-t", f"{win}.0"],
    ]:
        subprocess.run(cmd, check=True)


def open_branch(branch: str, worktree: Path, project_name: str) -> str | None:
    """Returns a session name to attach to (outside tmux only), else None."""
    in_tmux = bool(os.environ.get("TMUX"))

    if in_tmux:
        windows = subprocess.run(
            ["tmux", "list-windows", "-a", "-F", "#{session_name}:#{window_index}:#{window_name}"],
            capture_output=True,
            text=True,
        ).stdout.splitlines()
        for line in windows:
            parts = line.rsplit(":", 1)
            if len(parts) == 2 and parts[1] == branch:
                subprocess.run(["tmux", "switch-client", "-t", parts[0]])
                return None
        subprocess.run(["tmux", "new-window", "-n", branch, "-c", str(worktree)], check=True)
        win = subprocess.run(
            ["tmux", "display-message", "-p", "#{session_name}:#{window_index}"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        open_panes(win, worktree)
        return None
    else:
        session = f"{project_name}-{branch}"
        already_exists = subprocess.run(
            ["tmux", "has-session", "-t", session], capture_output=True
        ).returncode == 0
        if already_exists:
            return session
        subprocess.run(
            ["tmux", "new-session", "-d", "-s", session, "-n", branch, "-c", str(worktree)],
            check=True,
        )
        open_panes(f"{session}:{branch}", worktree)
        return session


def cmd_list(repo: Path) -> None:
    worktrees_dir = repo / ".claude" / "worktrees"
    if not worktrees_dir.exists():
        return
    for entry in sorted(worktrees_dir.iterdir()):
        if entry.is_dir():
            print(entry.name)


def cmd_open(branches: list[str], symlinks: list[str], repo: Path) -> None:
    project_name = repo.name
    attach_target: str | None = None
    for branch in branches:
        worktree = repo / ".claude" / "worktrees" / branch
        ensure_worktree(branch, repo, worktree, symlinks)
        target = open_branch(branch, worktree, project_name)
        if target and not attach_target:
            attach_target = target
    if attach_target:
        subprocess.run(["tmux", "attach-session", "-t", attach_target])


def main() -> None:
    # Allow `claude-session branch` without an explicit subcommand
    if len(sys.argv) > 1 and sys.argv[1] not in _KNOWN_SUBCOMMANDS and not sys.argv[1].startswith("-"):
        sys.argv.insert(1, "open")

    parser = argparse.ArgumentParser(prog="claude-session", description="Open git worktrees as tmux windows")
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", aliases=["ls"], help="List worktrees in .claude/worktrees/")

    open_p = sub.add_parser("open", help="Open one or more branches as tmux windows")
    open_p.add_argument("branches", nargs="+", metavar="branch")
    open_p.add_argument("-s", dest="symlinks", action="append", default=[], metavar="dir",
                        help="Symlink dir from repo root into new worktrees (repeatable)")

    args = parser.parse_args()

    repo = repo_root()
    if repo is None:
        print("claude-session: not inside a git repo", file=sys.stderr)
        sys.exit(1)

    if args.cmd in ("list", "ls"):
        cmd_list(repo)
    elif args.cmd == "open":
        cmd_open(args.branches, args.symlinks, repo)
