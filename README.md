# claude-session

Open git worktrees as tmux windows — one command to spin up a fully wired editing environment for any branch.

## What it does

`claude-session` automates the repetitive setup for branch-parallel workflows. Given a branch name it will:

1. Create a git worktree at `<repo>/.claude/worktrees/<branch>/`
2. Open the worktree in a tmux window (or session if you're outside tmux)
3. Split the window into three panes and launch your editor and `claude` automatically

The pane layout looks like this:

```
┌───────────────────┬───────────────────┐
│                   │                   │
│   $EDITOR         │   claude          │
│   (pane 0)        │   (pane 1)        │
│                   ├───────────────────┤
│                   │   spare shell     │
│                   │   (pane 2)        │
└───────────────────┴───────────────────┘
          main-vertical layout
```

Running multiple branches at once is supported — each gets its own window, and the first one is attached automatically.

## Requirements

- Python 3.12+
- git
- tmux

## Installation

```bash
pip install claude-session
```

Or with [uv](https://github.com/astral-sh/uv):

```bash
uv tool install claude-session
```

## Usage

### Open a branch

```bash
# Full form
claude-session open <branch>

# Shorthand — branch name with no subcommand is treated as "open"
claude-session <branch>

# Open several branches at once
claude-session open feat/auth feat/payments
```

If the branch doesn't exist locally yet, it is created. If a worktree already exists for the branch, the existing window is focused instead.

**Inside tmux:** a new window is created in the current session.  
**Outside tmux:** a detached session named `<repo>-<branch>` is created and then attached.

### Symlink directories into worktrees

Large directories (e.g. `node_modules`, `.venv`) don't need to be duplicated across every worktree. Use `-s` to symlink them from the main repo:

```bash
claude-session open feat/auth -s node_modules -s .venv
```

### List branch status

```bash
claude-session list   # or: claude-session ls
```

Prints a table showing which branches have a remote, a local ref, a worktree, and an open tmux window:

```
branch        remote  local  worktree  window
----------    ------  -----  --------  ------
feat/auth       ✓       ✓       ✓        ✓
feat/payments   ✓       ✓       -        -
main            ✓       ✓       -        -
```

### Remove a branch

```bash
# Remove worktree, close the tmux window/session, and delete the local branch
claude-session remove <branch>   # or: claude-session rm <branch>

# Force removal even with uncommitted changes or an unmerged branch
claude-session remove --force <branch>

# Remove the worktree but keep the local branch
claude-session remove --keep-branch <branch>
```

## Configuration

Create a `.claude-session.toml` file in the root of your repository to set project-wide defaults:

```toml
# Directories to symlink from the repo root into every new worktree
symlinks = ["node_modules", ".venv"]

# Override the editor launched in pane 0 (defaults to $EDITOR / $VISUAL / nvim)
editor = "vim"
```

`-s` flags passed on the command line are merged with `symlinks` from the config file (duplicates are removed).

## Editor selection

The editor launched in pane 0 is resolved in this order:

1. `editor` key in `.claude-session.toml`
2. `$EDITOR` environment variable
3. `$VISUAL` environment variable
4. `nvim` (fallback)

## Project layout

```
src/claude_session/
├── __init__.py       # Public re-exports
├── cli.py            # Argument parsing and entry point
├── config.py         # .claude-session.toml loader
├── exceptions.py     # SessionError
├── git.py            # GitClient — typed wrapper around git subprocess calls
├── runner.py         # ProcessRunner — subprocess abstraction
├── session.py        # WorktreeOrchestrator — coordinates git and tmux
└── tmux.py           # TmuxClient — typed wrapper around tmux subprocess calls
```

## Development

This project uses [uv](https://github.com/astral-sh/uv) for dependency management.

```bash
# Install dev dependencies
uv sync

# Run tests (100% coverage enforced)
uv run pytest

# Run tests with a coverage report
uv run pytest --cov-report=html
```

All git and tmux calls are isolated behind typed interfaces (`GitClient`, `TmuxClient`), so the test suite runs entirely without a real git repo or tmux server.
