"""Web routes for `/api/tools`: status, check, set, and remove (WS60 slice G)."""

import json
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path

from scenevoice.tools.settings import SETTING_NAMES

from .absolute_keys_file import absolute_keys_file
from .absolute_tools_file import absolute_tools_file
from .child_env import child_env
from .cli_result import CliResult
from .cli_runner import CliRunner
from .error_envelope import error_envelope
from .request import Request
from .response import Response
from .route_table import Handler
from .run_cli import run_cli
from .tools_cache import SETTING_TOOLS, TOOL_NAMES, ToolsCache

_FAIL_PREFIX = "scenevoice tools: FAIL "
_EMPTY_VALUE = "Enter a value to save."
_UNKNOWN_TOOL = "Unknown tool."
_TOOLS_CLI_FAILED = "SceneVoice could not run the tools command."


def _tools_response(cache: ToolsCache) -> Response:
    body = json.dumps(cache.view(), ensure_ascii=False).encode("utf-8")
    return Response(200, body, (("Content-Type", "application/json; charset=utf-8"),), no_store=True)


def _tools_failure(result: CliResult) -> Response:
    if not result.timed_out and result.returncode != -1:
        for line in result.stderr.split("\n"):
            message = line[len(_FAIL_PREFIX) :].strip() if line.startswith(_FAIL_PREFIX) else ""
            if message:
                return error_envelope("bad_request", message)
    return error_envelope("cli_failed", _TOOLS_CLI_FAILED)


def _setting_name_of(path: str) -> str | None:
    prefix = "/api/tools/"
    if not path.startswith(prefix):
        return None
    name = path[len(prefix) :]
    return name if name in SETTING_NAMES else None


def _put_tool_setting(run: CliRunner, lock: threading.Lock, cache: ToolsCache) -> Handler:
    def handle(request: Request) -> Response:
        name = _setting_name_of(request.path)
        if name is None:
            return error_envelope("not_found", "Nothing is here.")
        body = request.json_body
        value = body.get("value") if isinstance(body, dict) else None
        if not isinstance(value, str) or value.strip() == "":
            return error_envelope("bad_request", _EMPTY_VALUE)
        with lock:
            result = run(["tools", "set", name, value], None)
        if result.timed_out or result.returncode != 0:
            return _tools_failure(result)
        cache.refresh_settings()
        cache.start_check([SETTING_TOOLS[name]])
        return _tools_response(cache)

    return handle


def _delete_tool_setting(run: CliRunner, lock: threading.Lock, cache: ToolsCache) -> Handler:
    def handle(request: Request) -> Response:
        name = _setting_name_of(request.path)
        if name is None:
            return error_envelope("not_found", "Nothing is here.")
        with lock:
            result = run(["tools", "remove", name], None)
        if result.timed_out or result.returncode != 0:
            return _tools_failure(result)
        cache.refresh_settings()
        cache.start_check([SETTING_TOOLS[name]])
        return _tools_response(cache)

    return handle


def _post_check(cache: ToolsCache) -> Handler:
    def handle(request: Request) -> Response:
        body = request.json_body
        tool = body.get("tool") if isinstance(body, dict) else None
        if tool is not None:
            if not isinstance(tool, str) or tool not in TOOL_NAMES:
                return error_envelope("bad_request", _UNKNOWN_TOOL)
            cache.start_check([tool])
        else:
            cache.start_check()
        return _tools_response(cache)

    return handle


def register_tools_routes(
    *,
    cwd: Path,
    environ: Mapping[str, str],
    cache: ToolsCache,
    prefix: Sequence[str] | None = None,
    timeout: float = 30.0,
) -> dict[str, dict[str, Handler]]:
    """Route table entries for `/api/tools` (`GET`, `POST /api/tools/check`, `PUT`/`DELETE /api/tools/NAME`)."""
    env = child_env(absolute_tools_file(absolute_keys_file(environ)))
    lock = threading.Lock()

    def run(args: Sequence[str], stdin: bytes | None) -> CliResult:
        return run_cli(args, cwd=cwd, env=env, stdin=stdin, prefix=prefix, timeout=timeout)

    routes: dict[str, dict[str, Handler]] = {
        "/api/tools": {"GET": lambda _req: _tools_response(cache)},
        "/api/tools/check": {"POST": _post_check(cache)},
    }
    for name in SETTING_NAMES:
        routes[f"/api/tools/{name}"] = {
            "PUT": _put_tool_setting(run, lock, cache),
            "DELETE": _delete_tool_setting(run, lock, cache),
        }
    return routes
