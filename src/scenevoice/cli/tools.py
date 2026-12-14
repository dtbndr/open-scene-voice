import json
import os
import sys
from dataclasses import asdict

from scenevoice.tools.checks import TOOL_CHECKS
from scenevoice.tools.settings import (
    SETTING_NAMES,
    read_tools_file,
    remove_setting,
    resolve_setting,
    set_setting,
    tools_file_path,
)
from scenevoice.validation import Violation


def _say(message: str) -> None:
    print(f"scenevoice tools: {message}", file=sys.stderr)


def run_tools_command(args) -> int:
    path = tools_file_path(os.environ)
    if args.tools_command == "set":
        violation = set_setting(path, args.name, args.value)
        if violation is not None:
            _say(f"FAIL {violation.message}")
            return 1
        _say(f"saved {args.name}")
        return 0
    if args.tools_command == "remove":
        removed = remove_setting(path, args.name)
        if isinstance(removed, Violation):
            _say(f"FAIL {removed.message}")
            return 1
        _say(f"removed {args.name}" if removed else f"{args.name} was not saved")
        return 0
    return _report(path, probe=args.tools_command == "check", tool_name=getattr(args, "tool", None))


def _report(path, *, probe: bool, tool_name: str | None = None) -> int:
    """One JSON line; exit 0 whenever the report could be made, whatever is available."""
    saved = read_tools_file(path)
    if isinstance(saved, Violation):
        _say(f"FAIL {saved.message}")
        return 1
    checks = [tool for tool in TOOL_CHECKS if tool_name is None or tool.name == tool_name]
    tools = []
    for tool in checks:
        status = (tool.check if probe else tool.presence)(os.environ)
        entry: dict[str, object] = {
            "name": tool.name,
            "available": status.available,
            "path": status.path,
            "message": status.message,
        }
        if status.speakers is not None:
            entry["speakers"] = list(status.speakers)
        if status.models is not None:
            entry["models"] = list(status.models)
            entry["espeak_ready"] = bool(status.espeak_ready)
            entry["asr_ready"] = bool(status.asr_ready)
            entry["custom_model"] = status.custom_model
            entry["custom_error"] = status.custom_error
        tools.append(entry)
    settings = [{"name": name, **asdict(resolve_setting(name, os.environ))} for name in SETTING_NAMES]
    print(json.dumps({"path": str(path), "tools": tools, "settings": settings}, ensure_ascii=False))
    return 0
