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


def fake_whisper_tools(root: Path, transcript: bytes) -> dict[str, str]:
    """A tmp_path-only PATH with a fake `whisper-cli`, a model file and the environment naming it.

    The fake whisper writes `transcript` to `PREFIX.json` and appends its argv to `root/whisper_argv`.
    """
    user_bin = root / "user-bin"
    body = root / "transcript.json"
    body.write_bytes(transcript)
    model = root / "ggml-fake.bin"
    model.write_bytes(b"model")
    fake_tool(
        user_bin,
        "whisper-cli",
        f"open({str(root / 'whisper_argv')!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        "prefix = sys.argv[sys.argv.index('-of') + 1]\n"
        f"open(prefix + '.json', 'wb').write(open({str(body)!r}, 'rb').read())",
    )
    return tool_env({
        "PATH": str(user_bin),
        "HOME": str(root),
        "SCENEVOICE_WHISPER_MODEL": str(model),
        "SCENEVOICE_TOOLS_FILE": str(root / "tools.env"),
    })
