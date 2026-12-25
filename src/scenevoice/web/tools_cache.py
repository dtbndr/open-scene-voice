"""Background cached tool checks for the local web server (WS60 slice G)."""

import importlib.metadata
import json
import platform
import sys
import threading
import tomllib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from scenevoice.tools.checks import TOOL_CHECKS
from scenevoice.tools.local_http import LOCAL_HTTP_ASR_TOOL, LOCAL_HTTP_TOOL
from scenevoice.tools.local_starter import LOCAL_STARTER_TOOL
from scenevoice.tools.settings import (
    LOCAL_HTTP_ASR_MODEL,
    LOCAL_HTTP_ASR_URL,
    LOCAL_HTTP_DESIGN_MODEL,
    LOCAL_HTTP_DESIGN_URL,
    LOCAL_HTTP_MODEL,
    LOCAL_HTTP_URL,
    LOCAL_TTS_MODEL,
    SETTING_NAMES,
)

from .cli_argv_prefix import cli_argv_prefix
from .cli_result import CliResult
from .run_cli import run_cli
from .running_child import RunningChild
from .spawn_run import spawn_run
from .stop_process_group import stop_process_group

ToolState = Literal["checking", "ready", "not_ready"]

TOOL_NAMES: tuple[str, ...] = tuple(tool.name for tool in TOOL_CHECKS)

# Per-tool time limits: starter status and local-http/asr only probe offline/loopback.
TOOL_TIMEOUTS: dict[str, float] = {
    LOCAL_STARTER_TOOL: 15.0,
    LOCAL_HTTP_TOOL: 15.0,
    LOCAL_HTTP_ASR_TOOL: 15.0,
}

PROVIDER_TOOLS: dict[str, str] = {
    "local": LOCAL_STARTER_TOOL,
    "local_http": LOCAL_HTTP_TOOL,
}

SETTING_TOOLS: dict[str, tuple[str, ...]] = {
    LOCAL_TTS_MODEL: (LOCAL_STARTER_TOOL,),
    LOCAL_HTTP_URL: (LOCAL_HTTP_TOOL, LOCAL_HTTP_ASR_TOOL),
    LOCAL_HTTP_MODEL: (LOCAL_HTTP_TOOL,),
    LOCAL_HTTP_ASR_URL: (LOCAL_HTTP_ASR_TOOL,),
    LOCAL_HTTP_ASR_MODEL: (LOCAL_HTTP_ASR_TOOL,),
    LOCAL_HTTP_DESIGN_URL: (LOCAL_HTTP_TOOL,),
    LOCAL_HTTP_DESIGN_MODEL: (LOCAL_HTTP_TOOL,),
}

_CHECK_TIMED_OUT = "`{name}` check timed out"
_CHECK_FAILED = "SceneVoice could not check this tool."
_FALLBACK_VERSION = "0.10.0"


def detect_platform(
    platform_system: str | None = None,
    platform_machine: str | None = None,
) -> dict[str, str]:
    """Return normalized OS and CPU architecture for the local machine (`os`, `arch`)."""
    system = (sys.platform if platform_system is None else platform_system).lower()
    machine = (platform.machine() if platform_machine is None else platform_machine).lower()
    if system.startswith("darwin"):
        os_name = "macos"
    elif system.startswith("win"):
        os_name = "windows"
    else:
        os_name = "linux"
    if machine in ("arm64", "aarch64"):
        arch_name = "arm64"
    elif machine in ("x86_64", "amd64"):
        arch_name = "x64"
    else:
        arch_name = "other"
    return {"os": os_name, "arch": arch_name}


def app_version() -> str:
    """Return the installed SceneVoice version string (or pyproject.toml fallback)."""
    try:
        return importlib.metadata.version("scenevoice")
    except importlib.metadata.PackageNotFoundError:
        pyproject = Path(__file__).resolve().parents[3] / "pyproject.toml"
        if pyproject.is_file():
            try:
                data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
                ver = data.get("project", {}).get("version")
                if isinstance(ver, str) and ver.strip():
                    return ver.strip()
            except (OSError, tomllib.TOMLDecodeError):
                pass
        return _FALLBACK_VERSION


@dataclass(frozen=True)
class CachedStarterModel:
    id: str
    pack: str | None
    model_type: str
    speakers: tuple[str, ...]
    default_speaker: str | None
    supports_cloning: bool = False
    requires_espeak: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "pack": self.pack,
            "model_type": self.model_type,
            "speakers": list(self.speakers),
            "default_speaker": self.default_speaker,
            "supports_cloning": self.supports_cloning,
            "requires_espeak": self.requires_espeak,
        }


def _parse_starter_model(raw: object) -> CachedStarterModel | None:
    if not isinstance(raw, dict):
        return None
    model_id = raw.get("id")
    pack = raw.get("pack")
    model_type = raw.get("model_type")
    speakers = raw.get("speakers")
    default_speaker = raw.get("default_speaker")
    supports_cloning = raw.get("supports_cloning", False)
    requires_espeak = raw.get("requires_espeak", True)
    if type(supports_cloning) is not bool or type(requires_espeak) is not bool:
        return None
    default_speaker_ok = (
        (isinstance(default_speaker, str) and bool(default_speaker.strip()))
        or (default_speaker is None and supports_cloning)
    )
    if (
        not isinstance(model_id, str)
        or not model_id.strip()
        or (pack is not None and not isinstance(pack, str))
        or not isinstance(model_type, str)
        or not isinstance(speakers, list)
        or not all(isinstance(s, str) and s.strip() != "" for s in speakers)
        or not default_speaker_ok
    ):
        return None
    return CachedStarterModel(
        id=model_id,
        pack=pack,
        model_type=model_type,
        speakers=tuple(speakers),
        default_speaker=default_speaker,
        supports_cloning=supports_cloning,
        requires_espeak=requires_espeak,
    )


@dataclass(frozen=True)
class CachedTool:
    state: ToolState
    path: str | None = None
    message: str | None = None
    speakers: tuple[str, ...] | None = None
    models: tuple[CachedStarterModel, ...] | None = None
    espeak_ready: bool | None = None
    asr_ready: bool | None = None
    custom_model: CachedStarterModel | None = None
    custom_error: str | None = None


def _read_pipe(stream: Any, bucket: list[bytes]) -> None:
    if stream is None:
        return
    try:
        bucket.append(stream.read())
    except OSError:
        bucket.append(b"")


class ToolsCache:
    """In-memory cache of per-tool smoke checks and settings, updated in background threads.

    Each check runs `scenevoice tools check --tool NAME` in its own process group (`spawn_run`) with a per-tool
    timeout. `shutdown()` signals every still-running check child and its process group before returning.
    """

    def __init__(
        self,
        *,
        cwd: Path,
        env: Mapping[str, str],
        prefix: Sequence[str] | None = None,
        timeouts: Mapping[str, float] | None = None,
    ) -> None:
        self._cwd = cwd
        self._env = dict(env)
        self._prefix = list(prefix) if prefix is not None else None
        self._timeouts = dict(TOOL_TIMEOUTS if timeouts is None else timeouts)
        self._lock = threading.Lock()
        self._closed = False
        self._path = ""
        self._settings: list[dict[str, Any]] = [{"name": n, "value": None, "source": None, "problem": None} for n in SETTING_NAMES]
        self._tools: dict[str, CachedTool] = {name: CachedTool("not_ready") for name in TOOL_NAMES}
        self._generations: dict[str, int] = {name: 0 for name in TOOL_NAMES}
        self._children: dict[str, RunningChild] = {}
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        """Start background smoke checks for every tool."""
        self.start_check()

    def refresh_settings(self) -> None:
        """Run `scenevoice tools status` (no tool is executed) to refresh `path` and `settings`."""
        result = run_cli(["tools", "status"], cwd=self._cwd, env=self._env, prefix=self._prefix, timeout=10.0)
        self._apply_status_result(result)

    def _apply_status_result(self, result: CliResult) -> None:
        if result.timed_out or result.returncode != 0:
            return
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError:
            return
        if not isinstance(data, dict):
            return
        with self._lock:
            if isinstance(data.get("path"), str):
                self._path = data["path"]
            if isinstance(data.get("settings"), list):
                self._settings = list(data["settings"])

    def start_check(self, names: Sequence[str] | None = None) -> None:
        """Mark `names` (default: all tools) as `"checking"` and run each in a background thread."""
        targets = tuple(TOOL_NAMES if names is None else names)
        superseded: list[RunningChild] = []
        to_spawn: list[tuple[str, int]] = []
        with self._lock:
            if self._closed:
                return
            for name in targets:
                if name not in self._tools:
                    continue
                self._generations[name] += 1
                gen = self._generations[name]
                self._tools[name] = CachedTool("checking")
                old = self._children.pop(name, None)
                if old is not None:
                    superseded.append(old)
                to_spawn.append((name, gen))
        for old in superseded:
            stop_process_group(old, 0.2)
        for name, gen in to_spawn:
            thread = threading.Thread(target=self._run_one, args=(name, gen), daemon=True)
            with self._lock:
                if self._closed:
                    return
                self._threads = [t for t in self._threads if t.is_alive()]
                self._threads.append(thread)
            thread.start()

    def _run_one(self, name: str, gen: int) -> None:
        argv = [*(self._prefix if self._prefix is not None else cli_argv_prefix()), "tools", "check", "--tool", name]
        try:
            child = spawn_run(argv, cwd=self._cwd, env=self._env)
        except OSError:
            with self._lock:
                if not self._closed and self._generations[name] == gen:
                    self._tools[name] = CachedTool("not_ready", None, _CHECK_FAILED)
            return
        with self._lock:
            if self._closed or self._generations[name] != gen:
                should_stop = True
            else:
                self._children[name] = child
                should_stop = False
        if should_stop:
            stop_process_group(child, 0.2)
            child.wait()
            return

        out_bucket: list[bytes] = []
        err_bucket: list[bytes] = []
        waiter = threading.Thread(target=child.wait, daemon=True)
        out_reader = threading.Thread(target=_read_pipe, args=(child.proc.stdout, out_bucket), daemon=True)
        err_reader = threading.Thread(target=_read_pipe, args=(child.proc.stderr, err_bucket), daemon=True)
        waiter.start()
        out_reader.start()
        err_reader.start()

        timeout = self._timeouts.get(name, 60.0)
        timed_out = not child.exited.wait(timeout)
        if timed_out:
            stop_process_group(child, 0.5)
            child.exited.wait(1.0)
        waiter.join(1.0)
        out_reader.join(1.0)
        err_reader.join(1.0)

        code = child.proc.returncode
        stdout_text = b"".join(out_bucket).decode("utf-8", errors="replace")
        self._record_check_result(name, gen, child, timed_out, code, stdout_text)

    def _record_check_result(
        self,
        name: str,
        gen: int,
        child: RunningChild,
        timed_out: bool,
        code: int | None,
        stdout_text: str,
    ) -> None:
        parsed_tool: CachedTool | None = None
        parsed_path: str | None = None
        parsed_settings: list[dict[str, Any]] | None = None

        if not timed_out and code == 0:
            try:
                data = json.loads(stdout_text)
            except json.JSONDecodeError:
                data = None
            if isinstance(data, dict):
                if isinstance(data.get("path"), str):
                    parsed_path = data["path"]
                if isinstance(data.get("settings"), list):
                    parsed_settings = list(data["settings"])
                for entry in data.get("tools", ()):
                    if isinstance(entry, dict) and entry.get("name") == name:
                        available = entry.get("available") is True
                        speakers: tuple[str, ...] | None = None
                        if available:
                            raw_speakers = entry.get("speakers")
                            if (
                                isinstance(raw_speakers, list)
                                and raw_speakers
                                and all(isinstance(s, str) and s.strip() != "" for s in raw_speakers)
                            ):
                                speakers = tuple(raw_speakers)
                        models: tuple[CachedStarterModel, ...] | None = None
                        espeak_ready: bool | None = None
                        asr_ready: bool | None = None
                        custom_model: CachedStarterModel | None = None
                        custom_error: str | None = None
                        if name == LOCAL_STARTER_TOOL or isinstance(entry.get("models"), list):
                            raw_models = entry.get("models")
                            models = (
                                tuple(m for m in (_parse_starter_model(item) for item in raw_models) if m is not None)
                                if isinstance(raw_models, list)
                                else ()
                            )
                            espeak_ready = entry.get("espeak_ready") is True
                            asr_ready = entry.get("asr_ready") is True
                            custom_model = _parse_starter_model(entry.get("custom_model"))
                            raw_err = entry.get("custom_error")
                            custom_error = raw_err if isinstance(raw_err, str) else None
                        parsed_tool = CachedTool(
                            "ready" if available else "not_ready",
                            entry.get("path") if isinstance(entry.get("path"), str) else None,
                            entry.get("message") if isinstance(entry.get("message"), str) else None,
                            speakers,
                            models=models,
                            espeak_ready=espeak_ready,
                            asr_ready=asr_ready,
                            custom_model=custom_model,
                            custom_error=custom_error,
                        )
                        break

        if parsed_tool is None:
            msg = _CHECK_TIMED_OUT.format(name=name) if timed_out else _CHECK_FAILED
            parsed_tool = CachedTool("not_ready", None, msg)

        with self._lock:
            if self._children.get(name) is child:
                del self._children[name]
            if self._closed or self._generations[name] != gen:
                return
            self._tools[name] = parsed_tool
            if parsed_path is not None:
                self._path = parsed_path
            if parsed_settings is not None:
                self._settings = parsed_settings

    def tool_state(self, name: str) -> ToolState:
        with self._lock:
            entry = self._tools.get(name)
            return entry.state if entry is not None else "not_ready"

    def tool_speakers(self, name: str) -> tuple[str, ...] | None:
        with self._lock:
            entry = self._tools.get(name)
            if entry is None or entry.state != "ready":
                return None
            return entry.speakers

    def starter_snapshot(self) -> CachedTool:
        with self._lock:
            return self._tools.get(LOCAL_STARTER_TOOL, CachedTool("not_ready"))

    def starter_asr_ready(self) -> bool:
        with self._lock:
            entry = self._tools.get(LOCAL_STARTER_TOOL)
            return entry is not None and entry.asr_ready is True

    def view(self) -> dict[str, Any]:
        with self._lock:
            tools: list[dict[str, Any]] = []
            for name in TOOL_NAMES:
                tool = self._tools[name]
                item: dict[str, Any] = {
                    "name": name,
                    "state": tool.state,
                    "available": tool.state == "ready",
                    "path": tool.path,
                    "message": tool.message,
                }
                if name == LOCAL_STARTER_TOOL:
                    item["models"] = [m.to_dict() for m in tool.models] if tool.models is not None else []
                    item["espeak_ready"] = bool(tool.espeak_ready)
                    item["asr_ready"] = bool(tool.asr_ready)
                    item["custom_model"] = tool.custom_model.to_dict() if tool.custom_model is not None else None
                    item["custom_error"] = tool.custom_error
                tools.append(item)
            return {
                "path": self._path,
                "tools": tools,
                "settings": [dict(item) for item in self._settings],
                "platform": detect_platform(),
                "version": app_version(),
            }

    def shutdown(self) -> None:
        """Stop all running check children (and their process groups) and wait for their threads."""
        with self._lock:
            self._closed = True
            children = list(self._children.values())
            threads = [t for t in self._threads if t.is_alive()]
        for child in children:
            stop_process_group(child, 0.5)
        for thread in threads:
            thread.join(2.0)
