from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from claude_session import Config, GitClient, TmuxClient, TmuxWindow


@pytest.fixture
def mock_runner():
    return MagicMock()


@pytest.fixture
def git_client(mock_runner):
    return GitClient(mock_runner)


@pytest.fixture
def tmux_client(mock_runner):
    return TmuxClient(mock_runner)


@pytest.fixture
def mock_git(tmp_path):
    git = MagicMock(spec=GitClient)
    git.main_worktree.return_value = tmp_path
    git.local_branches.return_value = []
    git.remote_branch_names.return_value = set()
    return git


@pytest.fixture
def mock_tmux():
    tmux = MagicMock(spec=TmuxClient)
    tmux.in_session.return_value = True
    tmux.find_window_by_name.return_value = None
    tmux.new_window.return_value = TmuxWindow("s", 0, "branch")
    tmux.new_session.return_value = TmuxWindow("s", 0, "branch")
    tmux.open_window_names.return_value = set()
    tmux.kill_window.return_value = None
    tmux.kill_session.return_value = None
    return tmux


@pytest.fixture
def default_config():
    return Config()
