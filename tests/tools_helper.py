"""Fake executables for the tool tests: no real tool is ever run."""

import os
import sys
from pathlib import Path


def fake_tool(directory: Path, name: str, body: str) -> str:
    """Write `directory/name` as an executable Python script and return its absolute path."""
    directory.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        filename = name if name.lower().endswith((".cmd", ".bat", ".exe")) else f"{name}.cmd"
        path = directory / filename
        # Single-line polyglot header: cmd.exe runs python -x on this file and exits with
        # python's exit code (`call exit /b %%errorlevel%%` defers expansion until after python exits).
        path.write_text(
            f'@"{sys.executable}" -x "%~f0" %* & call exit /b %%errorlevel%%\nimport os, sys, time\n{body}\n',
            encoding="utf-8",
            newline="\n",
        )
        return str(path)
    path = directory / name
    path.write_text(f"#!{sys.executable}\nimport os, sys, time\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


def tool_env(base: dict[str, str]) -> dict[str, str]:
    """Return `base` with Windows runtime keys needed to execute `.cmd` fake tools."""
    if sys.platform != "win32":
        return base
    out = dict(base)
    for key in ("COMSPEC", "SYSTEMROOT"):
        if key in os.environ and key not in out:
            out[key] = os.environ[key]
    return out
