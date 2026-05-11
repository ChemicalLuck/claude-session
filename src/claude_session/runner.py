from __future__ import annotations

import subprocess

from claude_session.exceptions import SessionError


class ProcessRunner:
    """Thin wrapper around subprocess.run that surfaces errors uniformly."""

    def run(
        self,
        cmd: list[str],
        *,
        check: bool = False,
    ) -> subprocess.CompletedProcess[str]:
        try:
            return subprocess.run(cmd, capture_output=True, text=True, check=check)
        except subprocess.CalledProcessError as exc:
            raise SessionError(
                f"Command failed: {' '.join(cmd)}\n{exc.stderr.strip()}"
            ) from exc

    def returncode(self, cmd: list[str]) -> int:
        """Run a command and return its exit code without raising."""
        return subprocess.run(cmd, capture_output=True).returncode

    def output(self, cmd: list[str]) -> str:
        """Run a command and return stripped stdout; raises SessionError on failure."""
        result = self.run(cmd, check=True)
        return result.stdout.strip()
