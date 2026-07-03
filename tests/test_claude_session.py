from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

from claude_session import (
    BranchStatus,
    Config,
    GitClient,
    ProcessRunner,
    SessionError,
    TmuxClient,
    TmuxWindow,
    WorktreeOrchestrator,
    _run,
    load_config,
    main,
)


# ---------------------------------------------------------------------------
# Config / load_config
# ---------------------------------------------------------------------------


class TestConfig:
    def test_load_config_no_file(self, tmp_path):
        config = load_config(tmp_path)
        assert config.symlinks == []
        assert config.editor == ""

    def test_load_config_with_toml(self, tmp_path):
        (tmp_path / ".claude-session.toml").write_text(
            'symlinks = ["node_modules", "dist"]\neditor = "vim"\n'
        )
        config = load_config(tmp_path)
        assert config.symlinks == ["node_modules", "dist"]
        assert config.editor == "vim"

    def test_load_config_unknown_keys_ignored(self, tmp_path):
        (tmp_path / ".claude-session.toml").write_text(
            '[extra]\nfoo = "bar"\n'
        )
        config = load_config(tmp_path)
        assert config.symlinks == []
        assert config.editor == ""


# ---------------------------------------------------------------------------
# ProcessRunner  (subprocess is the boundary; patch is appropriate here)
# ---------------------------------------------------------------------------


class TestProcessRunner:
    @pytest.fixture(autouse=True)
    def _setup(self):
        self.runner = ProcessRunner()

    @pytest.mark.parametrize("check", [False, True])
    def test_run_passes_check_flag(self, check):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(stdout="ok", returncode=0)
            self.runner.run(["cmd"], check=check)
            mock_run.assert_called_once_with(
                ["cmd"], capture_output=True, text=True, check=check
            )

    def test_run_failure_raises_session_error(self):
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = subprocess.CalledProcessError(1, ["x"], stderr="oops\n")
            with pytest.raises(SessionError, match="Command failed"):
                self.runner.run(["x"], check=True)

    def test_returncode(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(returncode=42)
            assert self.runner.returncode(["cmd"]) == 42
            mock_run.assert_called_once_with(["cmd"], capture_output=True)

    def test_output_returns_stripped_stdout(self):
        with patch("subprocess.run") as mock_run:
            mock_run.return_value = MagicMock(stdout="  hello  \n", returncode=0)
            assert self.runner.output(["cmd"]) == "hello"

    def test_output_raises_on_failure(self):
        with patch("subprocess.run") as mock_run:
            mock_run.side_effect = subprocess.CalledProcessError(1, ["cmd"], stderr="err")
            with pytest.raises(SessionError):
                self.runner.output(["cmd"])


# ---------------------------------------------------------------------------
# TmuxWindow
# ---------------------------------------------------------------------------


class TestTmuxWindow:
    @pytest.mark.parametrize("line,expected", [
        ("main:2:editor", TmuxWindow("main", 2, "editor")),
        ("s:0:my:window", TmuxWindow("s", 0, "my:window")),  # colon in name
    ])
    def test_parse_valid(self, line, expected):
        assert TmuxWindow.parse(line) == expected

    @pytest.mark.parametrize("line", [
        "no-colons-here",
        "session:notanint:name",
    ])
    def test_parse_invalid_raises(self, line):
        with pytest.raises(SessionError, match="Unexpected tmux window format"):
            TmuxWindow.parse(line)

    def test_target(self):
        assert TmuxWindow("s", 3, "n").target == "s:3"

    @pytest.mark.parametrize("pane_idx,expected", [(0, "s:3.0"), (2, "s:3.2")])
    def test_pane_target(self, pane_idx, expected):
        assert TmuxWindow("s", 3, "n").pane_target(pane_idx) == expected


# ---------------------------------------------------------------------------
# GitClient
# ---------------------------------------------------------------------------


class TestGitClient:
    @pytest.fixture(autouse=True)
    def _setup(self, mock_runner, git_client):
        self.runner = mock_runner
        self.git = git_client
        self.repo = Path("/fake/repo")

    def test_main_worktree_found(self):
        self.runner.run.return_value = MagicMock(
            stdout="worktree /some/path\nbranch refs/heads/main\n"
        )
        assert self.git.main_worktree() == Path("/some/path")

    def test_main_worktree_not_found(self):
        self.runner.run.return_value = MagicMock(stdout="")
        assert self.git.main_worktree() is None

    @pytest.mark.parametrize("returncode,expected", [(0, True), (1, False)])
    def test_branch_exists(self, returncode, expected):
        self.runner.returncode.return_value = returncode
        assert self.git.branch_exists(self.repo, "main") is expected

    @pytest.mark.parametrize("create,expected_suffix", [
        (False, ["worktree", "add", "/fake/wt", "branch"]),
        (True,  ["worktree", "add", "-b", "branch", "/fake/wt"]),
    ])
    def test_add_worktree(self, create, expected_suffix):
        wt = Path("/fake/wt")
        self.git.add_worktree(self.repo, wt, "branch", create=create)
        self.runner.run.assert_called_once_with(
            ["git", "-C", str(self.repo)] + expected_suffix, check=True
        )

    def test_local_branches(self):
        self.runner.run.return_value = MagicMock(stdout="main\nfeat\n")
        assert self.git.local_branches(self.repo) == ["main", "feat"]

    def test_local_branches_empty(self):
        self.runner.run.return_value = MagicMock(stdout="")
        assert self.git.local_branches(self.repo) == []

    def test_remote_branch_names(self):
        self.runner.run.return_value = MagicMock(
            stdout="origin/main\norigin/feat\norigin/HEAD\n"
        )
        assert self.git.remote_branch_names(self.repo) == {"main", "feat"}

    def test_remote_branch_names_no_slash(self):
        self.runner.run.return_value = MagicMock(stdout="no-slash\n")
        assert self.git.remote_branch_names(self.repo) == set()

    def test_remove_worktree_without_force(self):
        wt = Path("/fake/wt")
        self.git.remove_worktree(self.repo, wt)
        self.runner.run.assert_called_once_with(
            ["git", "-C", str(self.repo), "worktree", "remove", str(wt)], check=True
        )

    def test_remove_worktree_with_force(self):
        wt = Path("/fake/wt")
        self.git.remove_worktree(self.repo, wt, force=True)
        self.runner.run.assert_called_once_with(
            ["git", "-C", str(self.repo), "worktree", "remove", str(wt), "--force"], check=True
        )

    @pytest.mark.parametrize("force,expected_flag", [(False, "-d"), (True, "-D")])
    def test_delete_branch(self, force, expected_flag):
        self.git.delete_branch(self.repo, "branch", force=force)
        self.runner.run.assert_called_once_with(
            ["git", "-C", str(self.repo), "branch", expected_flag, "branch"], check=True
        )


# ---------------------------------------------------------------------------
# TmuxClient
# ---------------------------------------------------------------------------


class TestTmuxClient:
    @pytest.fixture(autouse=True)
    def _setup(self, mock_runner, tmux_client):
        self.runner = mock_runner
        self.tmux = tmux_client
        self.worktree = Path("/fake/worktree")

    @pytest.mark.parametrize("tmux_env,expected", [
        ("/tmp/tmux-1000/default,12345,0", True),
        (None, False),
    ])
    def test_in_session(self, monkeypatch, tmux_env, expected):
        if tmux_env is None:
            monkeypatch.delenv("TMUX", raising=False)
        else:
            monkeypatch.setenv("TMUX", tmux_env)
        assert self.tmux.in_session() is expected

    def test_list_windows(self):
        self.runner.run.return_value = MagicMock(stdout="main:0:editor\nmain:1:browser\n")
        assert self.tmux.list_windows() == [
            TmuxWindow("main", 0, "editor"),
            TmuxWindow("main", 1, "browser"),
        ]

    def test_list_windows_empty(self):
        self.runner.run.return_value = MagicMock(stdout="")
        assert self.tmux.list_windows() == []

    @pytest.mark.parametrize("stdout,expected", [
        ("main:0:feature-x\n", TmuxWindow("main", 0, "feature-x")),
        ("main:0:other\n",     None),
    ])
    def test_find_window_by_name(self, stdout, expected):
        self.runner.run.return_value = MagicMock(stdout=stdout)
        assert self.tmux.find_window_by_name("feature-x") == expected

    def test_switch_to(self):
        self.tmux.switch_to(TmuxWindow("main", 2, "branch"))
        self.runner.run.assert_called_once_with(
            ["tmux", "switch-client", "-t", "main:2"]
        )

    def test_new_window_success(self):
        self.runner.output.return_value = "main:1:feature"
        window = self.tmux.new_window("feature", self.worktree)
        assert window == TmuxWindow("main", 1, "feature")
        self.runner.run.assert_called_once_with(
            ["tmux", "new-window", "-n", "feature", "-c", str(self.worktree)], check=True
        )

    def test_new_window_empty_display_message_raises(self):
        self.runner.output.return_value = ""
        with pytest.raises(SessionError, match="display-message returned no output"):
            self.tmux.new_window("feature", self.worktree)

    def test_new_session(self):
        window = self.tmux.new_session("proj-branch", "branch", self.worktree)
        assert window == TmuxWindow("proj-branch", 0, "branch")
        self.runner.run.assert_called_once_with(
            ["tmux", "new-session", "-d", "-s", "proj-branch",
             "-n", "branch", "-c", str(self.worktree)],
            check=True,
        )

    @pytest.mark.parametrize("returncode,expected", [(0, True), (1, False)])
    def test_session_exists(self, returncode, expected):
        self.runner.returncode.return_value = returncode
        assert self.tmux.session_exists("my-session") is expected

    def test_open_window_names(self):
        self.runner.run.return_value = MagicMock(stdout="main:0:feat\nmain:1:main\n")
        assert self.tmux.open_window_names() == {"feat", "main"}

    def test_kill_window(self):
        win = TmuxWindow("main", 2, "feat")
        self.tmux.kill_window(win)
        self.runner.run.assert_called_once_with(
            ["tmux", "kill-window", "-t", "main:2"], check=True
        )

    def test_kill_session(self):
        self.tmux.kill_session("my-session")
        self.runner.run.assert_called_once_with(
            ["tmux", "kill-session", "-t", "my-session"], check=True
        )

    @pytest.mark.parametrize("env_vars,expected_editor", [
        ({"EDITOR": "vim"}, "vim"),
        ({"VISUAL": "emacs"}, "emacs"),
        ({}, "nvim"),
    ])
    def test_setup_panes(self, monkeypatch, env_vars, expected_editor):
        monkeypatch.delenv("EDITOR", raising=False)
        monkeypatch.delenv("VISUAL", raising=False)
        for k, v in env_vars.items():
            monkeypatch.setenv(k, v)
        window = TmuxWindow("main", 0, "branch")
        self.tmux.setup_panes(window, self.worktree)
        wt = str(self.worktree)
        calls = self.runner.run.call_args_list
        assert len(calls) == 8
        assert call(["tmux", "send-keys", "-t", "main:0", expected_editor, "Enter"], check=True) in calls
        assert call(["tmux", "split-window", "-h", "-t", "main:0", "-c", wt], check=True) in calls
        assert call(["tmux", "send-keys", "-t", "main:0", "claude", "Enter"], check=True) in calls
        assert call(["tmux", "split-window", "-v", "-t", "main:0", "-c", wt], check=True) in calls
        assert call(["tmux", "select-layout", "-t", "main:0", "main-vertical"], check=True) in calls
        assert call(["tmux", "resize-pane", "-t", "main:0.0", "-x", "50%"], check=True) in calls
        assert call(["tmux", "resize-pane", "-t", "main:0.1", "-y", "50%"], check=True) in calls
        assert call(["tmux", "select-pane", "-t", "main:0.0"], check=True) in calls

    def test_attach_session(self):
        self.tmux.attach_session("my-session")
        self.runner.run.assert_called_once_with(["tmux", "attach-session", "-t", "my-session"])


# ---------------------------------------------------------------------------
# WorktreeOrchestrator
# ---------------------------------------------------------------------------


class TestWorktreeOrchestrator:
    def _make(self, mock_git, mock_tmux, repo: Path) -> WorktreeOrchestrator:
        return WorktreeOrchestrator(mock_git, mock_tmux, repo)

    def test_worktrees_dir(self, mock_git, mock_tmux, tmp_path):
        assert self._make(mock_git, mock_tmux, tmp_path).worktrees_dir == (
            tmp_path / ".claude" / "worktrees"
        )

    def test_list_worktrees_dir_absent(self, mock_git, mock_tmux, tmp_path):
        assert self._make(mock_git, mock_tmux, tmp_path).list_worktrees() == []

    def test_list_worktrees_returns_sorted_dirs_only(self, mock_git, mock_tmux, tmp_path):
        wt_dir = tmp_path / ".claude" / "worktrees"
        wt_dir.mkdir(parents=True)
        (wt_dir / "branchB").mkdir()
        (wt_dir / "branchA").mkdir()
        (wt_dir / "not-a-dir.txt").write_text("x")
        assert self._make(mock_git, mock_tmux, tmp_path).list_worktrees() == [
            "branchA", "branchB"
        ]

    def test_list_branch_statuses(self, mock_git, mock_tmux, tmp_path):
        mock_git.local_branches.return_value = ["main", "feat"]
        mock_git.remote_branch_names.return_value = {"main", "remote-only"}
        mock_tmux.open_window_names.return_value = {"feat"}
        wt_dir = tmp_path / ".claude" / "worktrees"
        (wt_dir / "feat").mkdir(parents=True)
        orc = self._make(mock_git, mock_tmux, tmp_path)
        statuses = orc.list_branch_statuses()
        by_name = {s.name: s for s in statuses}
        assert set(by_name) == {"main", "feat", "remote-only"}
        assert by_name["main"] == BranchStatus(
            "main", remote=True, local=True, worktree=False, window=False
        )
        assert by_name["feat"] == BranchStatus(
            "feat", remote=False, local=True, worktree=True, window=True
        )
        assert by_name["remote-only"] == BranchStatus(
            "remote-only", remote=True, local=False, worktree=False, window=False
        )

    # -- open_branches: inside tmux ----------------------------------------

    @pytest.mark.parametrize("existing_window", [TmuxWindow("s", 0, "branch"), None])
    def test_open_inside_tmux(self, mock_git, mock_tmux, tmp_path, existing_window):
        mock_tmux.in_session.return_value = True
        mock_tmux.find_window_by_name.return_value = existing_window
        wt = tmp_path / ".claude" / "worktrees" / "branch"
        wt.mkdir(parents=True)
        self._make(mock_git, mock_tmux, tmp_path).open_branches(["branch"], [])
        if existing_window:
            mock_tmux.switch_to.assert_called_once_with(existing_window)
            mock_tmux.setup_panes.assert_not_called()
        else:
            mock_tmux.new_window.assert_called_once_with("branch", wt)
            mock_tmux.setup_panes.assert_called_once()
        mock_tmux.attach_session.assert_not_called()

    # -- open_branches: outside tmux ---------------------------------------

    @pytest.mark.parametrize("session_exists,expect_new_session", [
        (False, True),
        (True,  False),
    ])
    def test_open_outside_tmux(
        self, mock_git, mock_tmux, tmp_path, session_exists, expect_new_session
    ):
        mock_tmux.in_session.return_value = False
        mock_tmux.session_exists.return_value = session_exists
        session_name = f"{tmp_path.name}-branch"
        mock_tmux.new_session.return_value = TmuxWindow(session_name, 0, "branch")
        wt = tmp_path / ".claude" / "worktrees" / "branch"
        wt.mkdir(parents=True)
        self._make(mock_git, mock_tmux, tmp_path).open_branches(["branch"], [])
        assert mock_tmux.new_session.called is expect_new_session
        mock_tmux.attach_session.assert_called_once_with(session_name)

    def test_open_outside_tmux_multiple_attaches_only_first(
        self, mock_git, mock_tmux, tmp_path
    ):
        mock_tmux.in_session.return_value = False
        mock_tmux.session_exists.return_value = False
        mock_tmux.new_session.side_effect = [
            TmuxWindow(f"{tmp_path.name}-b1", 0, "b1"),
            TmuxWindow(f"{tmp_path.name}-b2", 0, "b2"),
        ]
        for b in ("b1", "b2"):
            (tmp_path / ".claude" / "worktrees" / b).mkdir(parents=True)
        self._make(mock_git, mock_tmux, tmp_path).open_branches(["b1", "b2"], [])
        mock_tmux.attach_session.assert_called_once_with(f"{tmp_path.name}-b1")

    # -- _ensure_worktree --------------------------------------------------

    def test_ensure_worktree_skips_if_already_exists(self, mock_git, mock_tmux, tmp_path):
        wt = tmp_path / ".claude" / "worktrees" / "branch"
        wt.mkdir(parents=True)
        self._make(mock_git, mock_tmux, tmp_path)._ensure_worktree("branch", wt, [])
        mock_git.add_worktree.assert_not_called()

    @pytest.mark.parametrize("branch_exists,expected_create", [
        (True, False),
        (False, True),
    ])
    def test_ensure_worktree_calls_add_worktree(
        self, mock_git, mock_tmux, tmp_path, branch_exists, expected_create
    ):
        wt = tmp_path / ".claude" / "worktrees" / "branch"
        mock_git.branch_exists.return_value = branch_exists
        self._make(mock_git, mock_tmux, tmp_path)._ensure_worktree("branch", wt, [])
        mock_git.add_worktree.assert_called_once_with(
            tmp_path, wt, "branch", create=expected_create
        )

    def test_ensure_worktree_creates_symlinks(self, mock_git, mock_tmux, tmp_path):
        repo = tmp_path / "repo"
        repo.mkdir()
        (repo / "node_modules").mkdir()
        wt = repo / ".claude" / "worktrees" / "branch"
        mock_git.branch_exists.return_value = True

        def _create_wt(*_args, **_kwargs):
            wt.mkdir(parents=True)

        mock_git.add_worktree.side_effect = _create_wt
        WorktreeOrchestrator(mock_git, mock_tmux, repo)._ensure_worktree(
            "branch", wt, ["node_modules"]
        )
        assert (wt / "node_modules").is_symlink()
        assert (wt / "node_modules").resolve() == (repo / "node_modules").resolve()

    # -- remove_branches ---------------------------------------------------

    @pytest.mark.parametrize("window_exists,session_exists,expect_kill_window,expect_kill_session", [
        (True,  False, True,  False),
        (False, True,  False, True),
        (False, False, False, False),
    ])
    def test_remove_branches_tmux(
        self, mock_git, mock_tmux, tmp_path,
        window_exists, session_exists, expect_kill_window, expect_kill_session
    ):
        win = TmuxWindow("s", 0, "branch") if window_exists else None
        mock_tmux.find_window_by_name.return_value = win
        mock_tmux.session_exists.return_value = session_exists
        mock_git.branch_exists.return_value = False
        orc = self._make(mock_git, mock_tmux, tmp_path)
        orc.remove_branches(["branch"])
        assert mock_tmux.kill_window.called is expect_kill_window
        assert mock_tmux.kill_session.called is expect_kill_session

    def test_remove_branches_removes_worktree(self, mock_git, mock_tmux, tmp_path):
        mock_tmux.find_window_by_name.return_value = None
        mock_tmux.session_exists.return_value = False
        wt = tmp_path / ".claude" / "worktrees" / "branch"
        wt.mkdir(parents=True)
        mock_git.branch_exists.return_value = False
        orc = self._make(mock_git, mock_tmux, tmp_path)
        orc.remove_branches(["branch"])
        mock_git.remove_worktree.assert_called_once_with(tmp_path, wt, force=False)

    def test_remove_branches_force(self, mock_git, mock_tmux, tmp_path):
        mock_tmux.find_window_by_name.return_value = None
        mock_tmux.session_exists.return_value = False
        wt = tmp_path / ".claude" / "worktrees" / "branch"
        wt.mkdir(parents=True)
        mock_git.branch_exists.return_value = True
        orc = self._make(mock_git, mock_tmux, tmp_path)
        orc.remove_branches(["branch"], force=True)
        mock_git.remove_worktree.assert_called_once_with(tmp_path, wt, force=True)
        mock_git.delete_branch.assert_called_once_with(tmp_path, "branch", force=True)

    def test_remove_branches_keep_branch(self, mock_git, mock_tmux, tmp_path):
        mock_tmux.find_window_by_name.return_value = None
        mock_tmux.session_exists.return_value = False
        mock_git.branch_exists.return_value = True
        orc = self._make(mock_git, mock_tmux, tmp_path)
        orc.remove_branches(["branch"], keep_branch=True)
        mock_git.delete_branch.assert_not_called()


# ---------------------------------------------------------------------------
# _run() — full behaviour via DI, no patching
# ---------------------------------------------------------------------------


class TestRun:
    @pytest.mark.parametrize("cmd", ["list", "ls"])
    def test_list_commands_show_status_table(
        self, mock_git, mock_tmux, tmp_path, capsys, cmd
    ):
        wt_dir = tmp_path / ".claude" / "worktrees"
        (wt_dir / "b").mkdir(parents=True)
        (wt_dir / "a").mkdir(parents=True)
        _run(mock_git, mock_tmux, ["cs", cmd])
        out = capsys.readouterr().out
        assert "branch" in out  # header present
        assert "a" in out
        assert "b" in out

    def test_list_shows_status_table(self, mock_git, mock_tmux, tmp_path, capsys):
        mock_git.local_branches.return_value = ["main"]
        mock_git.remote_branch_names.return_value = {"main", "remote-feat"}
        mock_tmux.open_window_names.return_value = set()
        _run(mock_git, mock_tmux, ["cs", "list"])
        out = capsys.readouterr().out
        assert "main" in out
        assert "remote-feat" in out
        assert "✓" in out
        assert "remote" in out  # header column

    @pytest.mark.parametrize("argv", [
        ["cs", "open", "my-branch"],
        ["cs", "my-branch"],           # bare branch shorthand
    ])
    def test_open_branch(self, mock_git, mock_tmux, tmp_path, argv):
        wt = tmp_path / ".claude" / "worktrees" / "my-branch"
        wt.mkdir(parents=True)
        mock_tmux.new_window.return_value = TmuxWindow("s", 0, "my-branch")
        _run(mock_git, mock_tmux, argv)
        mock_tmux.new_window.assert_called_once_with("my-branch", wt)

    def test_open_with_symlink_flag(self, mock_git, mock_tmux, tmp_path):
        (tmp_path / "node_modules").mkdir()
        wt = tmp_path / ".claude" / "worktrees" / "branch"
        mock_git.branch_exists.return_value = True
        mock_tmux.new_window.return_value = TmuxWindow("s", 0, "branch")

        def _create_wt(*_, **__):
            wt.mkdir(parents=True)

        mock_git.add_worktree.side_effect = _create_wt
        _run(mock_git, mock_tmux, ["cs", "open", "branch", "-s", "node_modules"])
        assert (wt / "node_modules").is_symlink()

    def test_config_symlinks_merged_with_cli_symlinks(self, mock_git, mock_tmux, tmp_path):
        (tmp_path / ".claude-session.toml").write_text('symlinks = ["node_modules"]\n')
        (tmp_path / "node_modules").mkdir()
        (tmp_path / "dist").mkdir()
        wt = tmp_path / ".claude" / "worktrees" / "branch"
        mock_git.branch_exists.return_value = True
        mock_tmux.new_window.return_value = TmuxWindow("s", 0, "branch")

        def _create_wt(*_, **__):
            wt.mkdir(parents=True)

        mock_git.add_worktree.side_effect = _create_wt
        _run(mock_git, mock_tmux, ["cs", "open", "branch", "-s", "dist"])
        assert (wt / "node_modules").is_symlink()
        assert (wt / "dist").is_symlink()

    def test_remove_command(self, mock_git, mock_tmux, tmp_path):
        mock_tmux.find_window_by_name.return_value = None
        mock_tmux.session_exists.return_value = False
        mock_git.branch_exists.return_value = True
        _run(mock_git, mock_tmux, ["cs", "remove", "branch"])
        mock_git.delete_branch.assert_called_once_with(tmp_path, "branch", force=False)

    def test_remove_alias_rm(self, mock_git, mock_tmux, tmp_path):
        mock_tmux.find_window_by_name.return_value = None
        mock_tmux.session_exists.return_value = False
        mock_git.branch_exists.return_value = False
        _run(mock_git, mock_tmux, ["cs", "rm", "branch"])
        mock_git.delete_branch.assert_not_called()

    def test_remove_with_force(self, mock_git, mock_tmux, tmp_path):
        mock_tmux.find_window_by_name.return_value = None
        mock_tmux.session_exists.return_value = False
        mock_git.branch_exists.return_value = True
        _run(mock_git, mock_tmux, ["cs", "remove", "--force", "branch"])
        mock_git.delete_branch.assert_called_once_with(tmp_path, "branch", force=True)

    def test_remove_keep_branch(self, mock_git, mock_tmux, tmp_path):
        mock_tmux.find_window_by_name.return_value = None
        mock_tmux.session_exists.return_value = False
        mock_git.branch_exists.return_value = True
        _run(mock_git, mock_tmux, ["cs", "remove", "--keep-branch", "branch"])
        mock_git.delete_branch.assert_not_called()

    def test_not_in_git_repo_exits_1(self, mock_git, mock_tmux, capsys):
        mock_git.main_worktree.return_value = None
        with pytest.raises(SystemExit) as exc:
            _run(mock_git, mock_tmux, ["cs", "list"])
        assert exc.value.code == 1
        assert "not inside a git repo" in capsys.readouterr().err

    def test_session_error_exits_1(self, mock_git, mock_tmux, tmp_path, capsys):
        wt = tmp_path / ".claude" / "worktrees" / "branch"
        wt.mkdir(parents=True)
        mock_tmux.new_window.side_effect = SessionError("boom")
        with pytest.raises(SystemExit) as exc:
            _run(mock_git, mock_tmux, ["cs", "open", "branch"])
        assert exc.value.code == 1
        assert "boom" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# main() — minimal bootstrap test to cover the two wiring lines
# ---------------------------------------------------------------------------


def test_main_bootstraps_runner_and_calls_run():
    with patch("claude_session.cli._run") as mock_run, \
         patch("claude_session.cli.ProcessRunner") as MockPR, \
         patch("claude_session.cli.GitClient") as MockGit, \
         patch("claude_session.cli.TmuxClient") as MockTmux:
        main()
    runner = MockPR.return_value
    MockGit.assert_called_once_with(runner)
    MockTmux.assert_called_once_with(runner)
    mock_run.assert_called_once_with(MockGit.return_value, MockTmux.return_value, sys.argv)
