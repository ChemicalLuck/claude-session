from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from claude_session.exceptions import SessionError
from claude_session.runner import ProcessRunner

_PANE_EDITOR = 0
_PANE_CLAUDE = 1
_PANE_SPARE = 2


@dataclass(frozen=True)
class TmuxWindow:
    """Immutable snapshot of one tmux window entry."""

    session: str
    index: int
    name: str

    @classmethod
    def parse(cls, line: str) -> TmuxWindow:
        """Parse a line from: tmux list-windows -F '#{session_name}:#{window_index}:#{window_name}'"""
        try:
            session, index_str, *rest = line.split(":")
            return cls(session=session, index=int(index_str), name=":".join(rest))
        except (ValueError, TypeError) as exc:
            raise SessionError(f"Unexpected tmux window format: {line!r}") from exc

    @property
    def target(self) -> str:
        """Canonical tmux target for this window: session_name:window_index"""
        return f"{self.session}:{self.index}"

    def pane_target(self, pane_index: int) -> str:
        """Canonical tmux target for a pane: session_name:window_index.pane_index"""
        return f"{self.session}:{self.index}.{pane_index}"


class TmuxClient:
    """All tmux subprocess calls behind a typed interface."""

    def __init__(self, runner: ProcessRunner) -> None:
        self._runner = runner

    def in_session(self) -> bool:
        """Return True when running inside a tmux session."""
        return bool(os.environ.get("TMUX"))

    def list_windows(self) -> list[TmuxWindow]:
        """Return all windows across all sessions."""
        result = self._runner.run([
            "tmux", "list-windows", "-a",
            "-F", "#{session_name}:#{window_index}:#{window_name}",
        ])
        return [TmuxWindow.parse(line) for line in result.stdout.splitlines() if line]

    def find_window_by_name(self, name: str) -> TmuxWindow | None:
        """Return the first window whose name matches, or None."""
        for window in self.list_windows():
            if window.name == name:
                return window
        return None

    def switch_to(self, window: TmuxWindow) -> None:
        self._runner.run(["tmux", "switch-client", "-t", window.target])

    def new_window(self, name: str, cwd: Path) -> TmuxWindow:
        """Create a new window in the current session and return its identity."""
        self._runner.run(["tmux", "new-window", "-n", name, "-c", str(cwd)], check=True)
        raw = self._runner.output([
            "tmux", "display-message", "-p",
            "#{session_name}:#{window_index}:#{window_name}",
        ])
        if not raw:
            raise SessionError("tmux display-message returned no output after new-window")
        return TmuxWindow.parse(raw)

    def new_session(self, session: str, window_name: str, cwd: Path) -> TmuxWindow:
        """Create a detached session and return its first window's identity."""
        self._runner.run(
            ["tmux", "new-session", "-d", "-s", session, "-n", window_name, "-c", str(cwd)],
            check=True,
        )
        # Detached session: first window is always index 0
        return TmuxWindow(session=session, index=0, name=window_name)

    def session_exists(self, session: str) -> bool:
        return self._runner.returncode(["tmux", "has-session", "-t", session]) == 0

    def open_window_names(self) -> set[str]:
        return {w.name for w in self.list_windows()}

    def kill_window(self, window: TmuxWindow) -> None:
        self._runner.run(["tmux", "kill-window", "-t", window.target], check=True)

    def kill_session(self, session: str) -> None:
        self._runner.run(["tmux", "kill-session", "-t", session], check=True)

    def setup_panes(self, window: TmuxWindow, cwd: Path) -> None:
        """Open editor, claude, and a spare pane with a main-vertical layout."""
        editor = os.environ.get("EDITOR") or os.environ.get("VISUAL") or "nvim"
        wt = str(cwd)
        win = window.target
        commands: list[list[str]] = [
            # Pane 0 (EDITOR): already open, launch editor
            ["tmux", "send-keys", "-t", win, editor, "Enter"],
            # Split right → pane 1 (CLAUDE)
            ["tmux", "split-window", "-h", "-t", win, "-c", wt],
            ["tmux", "send-keys", "-t", win, "claude", "Enter"],
            # Split pane 1 down → pane 2 (SPARE)
            ["tmux", "split-window", "-v", "-t", win, "-c", wt],
            ["tmux", "select-layout", "-t", win, "main-vertical"],
            ["tmux", "resize-pane", "-t", window.pane_target(_PANE_EDITOR), "-x", "50%"],
            ["tmux", "resize-pane", "-t", window.pane_target(_PANE_CLAUDE), "-y", "50%"],
            ["tmux", "select-pane", "-t", window.pane_target(_PANE_EDITOR)],
        ]
        for cmd in commands:
            self._runner.run(cmd, check=True)

    def attach_session(self, session: str) -> None:
        # No check=True — the user detaching is not an error
        self._runner.run(["tmux", "attach-session", "-t", session])
