"""Fake executables for the tool tests: no real tool is ever run."""

import sys
from pathlib import Path


def fake_tool(directory: Path, name: str, body: str) -> str:
    """Write `directory/name` as an executable Python script and return its absolute path."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(f"#!{sys.executable}\nimport os, sys, time\n{body}\n", encoding="utf-8")
    path.chmod(0o755)
    return str(path)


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
    return {
        "PATH": str(user_bin),
        "HOME": str(root),
        "SCENEVOICE_WHISPER_MODEL": str(model),
        "SCENEVOICE_TOOLS_FILE": str(root / "tools.env"),
    }
