"""The only way SceneVoice runs a user-installed command: no shell, an absolute path, captured output."""

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

RUN_PREFIX = ".sv-run-"
# An address nothing serves: a tool that tries to download through a proxy fails at once.
_DEAD_PROXY = "http://127.0.0.1:9"
_EXCERPT_LIMIT = 200


@dataclass(frozen=True)
class ToolResult:
    """`problem` is None exactly when `ok`; otherwise one bounded line."""

    ok: bool
    stdout: bytes
    problem: str | None


def tool_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment a tool gets: no provider key, offline, and no usable proxy."""
    # Imported here: the web package imports the synth package, which uses this module.
    from scenevoice.web.child_env import child_env

    env = child_env(environ)
    env["HF_HUB_OFFLINE"] = "1"
    env["TRANSFORMERS_OFFLINE"] = "1"
    for key in [k for k in env if k.upper() == "NO_PROXY"]:
        env.pop(key, None)
    proxy_names = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")
    if os.name == "nt":
        for key in [k for k in env if k.upper() in proxy_names]:
            env.pop(key, None)
        for name in proxy_names:
            env[name] = _DEAD_PROXY
    else:
        for name in proxy_names:
            env[name] = env[name.lower()] = _DEAD_PROXY
    return env


def run_tool(
    argv: Sequence[str],
    *,
    environ: Mapping[str, str],
    cwd: Path,
    timeout: float,
    stdin: str = "",
    output: Path | None = None,
) -> ToolResult:
    """Run `argv` (argv[0] absolute) with `stdin` as its input.

    Success is exit 0 and, when `output` names the file the tool had to write, that file being non-empty.
    The child stays in this process group, so cancelling the CLI run reaches it too.
    """
    if not Path(argv[0]).is_absolute():
        raise ValueError("a tool must be run by its absolute path")
    name = os.path.basename(argv[0])
    try:
        done = subprocess.run(
            list(argv),
            shell=False,
            cwd=cwd,
            env=tool_env(environ),
            input=stdin.encode("utf-8"),
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return ToolResult(False, b"", f"`{name}` did not finish within {timeout:g} seconds")
    except OSError as error:
        return ToolResult(False, b"", f"`{name}` could not be started: {error.strerror}")
    if done.returncode != 0:
        detail = _excerpt(done.stderr) or _excerpt(done.stdout)
        problem = f"`{name}` failed with exit code {done.returncode}"
        return ToolResult(False, done.stdout, f"{problem}: {detail}" if detail else problem)
    if output is not None and not _non_empty_file(output):
        return ToolResult(False, done.stdout, f"`{name}` produced no output")
    return ToolResult(True, done.stdout, None)


@contextmanager
def run_folder(project_dir: Path) -> Iterator[Path]:
    """A temp folder inside the project for one run's outputs, also the tool's cwd; always removed.

    Leftovers of earlier runs that never got to clean up are removed first.
    """
    _sweep_run_folders(project_dir)
    with _temp_folder(project_dir) as folder:
        yield folder


@contextmanager
def smoke_folder() -> Iterator[Path]:
    """A private (0700) temp folder for a run that has no project; always removed."""
    with _temp_folder(None) as folder:
        yield folder


@contextmanager
def _temp_folder(parent: Path | None) -> Iterator[Path]:
    folder = Path(tempfile.mkdtemp(prefix=RUN_PREFIX, dir=parent)).absolute()
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _sweep_run_folders(project_dir: Path) -> None:
    """Only real directories directly in `project_dir` with the prefix; a link is never followed."""
    with os.scandir(project_dir) as entries:
        leftovers = [e.path for e in entries if e.name.startswith(RUN_PREFIX) and e.is_dir(follow_symlinks=False)]
    for path in leftovers:
        shutil.rmtree(path, ignore_errors=True)


def _excerpt(raw: bytes) -> str:
    """The last non-blank line, printable characters only, bounded."""
    lines = [line.strip() for line in raw.decode("utf-8", errors="replace").splitlines() if line.strip()]
    if not lines:
        return ""
    return "".join(c for c in lines[-1] if c.isprintable())[:_EXCERPT_LIMIT]


def _non_empty_file(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False
