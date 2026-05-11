from __future__ import annotations

import argparse
import sys

from claude_session.config import load_config
from claude_session.exceptions import SessionError
from claude_session.git import GitClient
from claude_session.runner import ProcessRunner
from claude_session.session import BranchStatus, WorktreeOrchestrator
from claude_session.tmux import TmuxClient

_KNOWN_SUBCOMMANDS = {"list", "ls", "open", "remove", "rm"}


def _print_status_table(statuses: list[BranchStatus]) -> None:
    w = max((len(s.name) for s in statuses), default=len("branch"))
    w = max(w, len("branch"))

    def _row(name: str, remote: str, local: str, worktree: str, window: str) -> str:
        return f"{name:<{w}}  {remote:^6}  {local:^5}  {worktree:^8}  {window:^6}"

    print(_row("branch", "remote", "local", "worktree", "window"))
    print(_row("-" * w, "------", "-----", "--------", "------"))
    for s in statuses:
        print(_row(
            s.name,
            "✓" if s.remote else "-",
            "✓" if s.local else "-",
            "✓" if s.worktree else "-",
            "✓" if s.window else "-",
        ))


def _run(git: GitClient, tmux: TmuxClient, argv: list[str]) -> None:
    """Core logic with injected dependencies; separated from main() for testability."""
    _argv = list(argv)  # don't mutate the caller's list
    if len(_argv) > 1 and _argv[1] not in _KNOWN_SUBCOMMANDS and not _argv[1].startswith("-"):
        _argv.insert(1, "open")

    parser = argparse.ArgumentParser(
        prog="claude-session",
        description="Open git worktrees as tmux windows",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    sub.add_parser("list", aliases=["ls"], help="List worktrees in .claude/worktrees/")

    open_p = sub.add_parser("open", help="Open one or more branches as tmux windows")
    open_p.add_argument("branches", nargs="+", metavar="branch")
    open_p.add_argument(
        "-s", dest="symlinks", action="append", default=[], metavar="dir",
        help="Symlink dir from repo root into new worktrees (repeatable)",
    )

    rm_p = sub.add_parser(
        "remove", aliases=["rm"],
        help="Remove worktrees, close tmux windows, and delete local branches",
    )
    rm_p.add_argument("branches", nargs="+", metavar="branch")
    rm_p.add_argument(
        "-f", "--force", action="store_true",
        help="Force removal even with uncommitted changes or unmerged branch",
    )
    rm_p.add_argument(
        "--keep-branch", action="store_true",
        help="Remove the worktree but keep the local git branch",
    )

    args = parser.parse_args(_argv[1:])

    repo = git.main_worktree()
    if repo is None:
        print("claude-session: not inside a git repo", file=sys.stderr)
        sys.exit(1)

    config = load_config(repo)
    orchestrator = WorktreeOrchestrator(git, tmux, repo)

    try:
        if args.cmd in ("list", "ls"):
            _print_status_table(orchestrator.list_branch_statuses())
        elif args.cmd == "open":
            symlinks = list(dict.fromkeys(config.symlinks + args.symlinks))
            orchestrator.open_branches(args.branches, symlinks)
        elif args.cmd in ("remove", "rm"):
            orchestrator.remove_branches(
                args.branches, force=args.force, keep_branch=args.keep_branch
            )
    except SessionError as exc:
        print(f"claude-session: {exc}", file=sys.stderr)
        sys.exit(1)


def main() -> None:
    runner = ProcessRunner()
    _run(GitClient(runner), TmuxClient(runner), sys.argv)
