from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

CONFIG_FILE = ".claude-session.toml"


@dataclass
class Config:
    symlinks: list[str] = field(default_factory=list)
    editor: str = ""  # empty → fall back to $EDITOR / $VISUAL / "nvim"


def load_config(repo: Path) -> Config:
    path = repo / CONFIG_FILE
    if not path.exists():
        return Config()
    with path.open("rb") as f:
        data = tomllib.load(f)
    return Config(
        symlinks=data.get("symlinks", []),
        editor=data.get("editor", ""),
    )
