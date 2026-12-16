"""The tool settings, from the environment or the per-user tools file. Never secrets."""

import os
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv.parser import parse_stream

from scenevoice.keys.key_file_path import key_file_path
from scenevoice.keys.quote_key_value import quote_key_value
from scenevoice.validation import Violation
from scenevoice.validation.regular_file_problem import regular_file_problem

LOCAL_TTS_MODEL = "SCENEVOICE_LOCAL_TTS_MODEL"
LOCAL_HTTP_URL = "SCENEVOICE_LOCAL_HTTP_URL"
LOCAL_HTTP_MODEL = "SCENEVOICE_LOCAL_HTTP_MODEL"
LOCAL_HTTP_ASR_URL = "SCENEVOICE_LOCAL_HTTP_ASR_URL"
LOCAL_HTTP_ASR_MODEL = "SCENEVOICE_LOCAL_HTTP_ASR_MODEL"
LOCAL_HTTP_DESIGN_URL = "SCENEVOICE_LOCAL_HTTP_DESIGN_URL"
LOCAL_HTTP_DESIGN_MODEL = "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL"
SETTING_NAMES = (
    LOCAL_TTS_MODEL,
    LOCAL_HTTP_URL,
    LOCAL_HTTP_MODEL,
    LOCAL_HTTP_ASR_URL,
    LOCAL_HTTP_ASR_MODEL,
    LOCAL_HTTP_DESIGN_URL,
    LOCAL_HTTP_DESIGN_MODEL,
)
_RULE = "tools-file"


@dataclass(frozen=True)
class Setting:
    """A usable `value`, or a `problem` with the one found, or neither when unset."""

    value: str | None
    source: str | None
    problem: str | None


def tools_file_path(environ: Mapping[str, str], *, home: Path | None = None) -> Path:
    """`SCENEVOICE_TOOLS_FILE`, else `tools.env` beside the default key file (not beside a key-file override)."""
    override = environ.get("SCENEVOICE_TOOLS_FILE", "")
    if override.strip():
        return Path(override)
    without_override = {k: v for k, v in environ.items() if k != "SCENEVOICE_KEYS_FILE"}
    return key_file_path(without_override, home=home).with_name("tools.env")


def setting_problem(name: str, value: str) -> str | None:
    """Why `value` cannot be used for `name`, else None. The one check for both sources."""
    if not value.strip() or not value.isprintable():
        return f"{name} must be a non-blank line of text"
    if name in (LOCAL_HTTP_URL, LOCAL_HTTP_ASR_URL, LOCAL_HTTP_DESIGN_URL):
        from scenevoice.tools.local_http import local_http_url_problem

        return local_http_url_problem(value, setting_name=name)
    if name in (LOCAL_TTS_MODEL, LOCAL_HTTP_MODEL, LOCAL_HTTP_ASR_MODEL, LOCAL_HTTP_DESIGN_MODEL):
        return None
    return f"unknown tool setting: {name}"


def read_tools_file(path: Path) -> dict[str, str] | Violation:
    """The non-blank values of the known settings in `path`; a missing file is `{}`."""
    if regular_file_problem(path) is not None:
        return Violation(_RULE, f"tools file {path} is not a regular file")
    try:
        with open(path, encoding="utf-8") as stream:
            bindings = list(parse_stream(stream))
    except FileNotFoundError:
        return {}
    except (OSError, UnicodeDecodeError):
        return Violation(_RULE, f"could not read tools file {path}")
    for binding in bindings:
        if binding.error:
            return Violation(_RULE, f"tools file {path}: line {binding.original.line} is not NAME=value")
    return {b.key: b.value for b in bindings if b.key in SETTING_NAMES and b.value and b.value.strip()}


def resolve_setting(name: str, environ: Mapping[str, str]) -> Setting:
    """The process environment first, then the tools file. `./.env` is never read."""
    value = environ.get(name, "")
    source = "environment"
    if not value.strip():
        saved = read_tools_file(tools_file_path(environ))
        if isinstance(saved, Violation):
            return Setting(None, None, saved.message)
        if name not in saved:
            return Setting(None, None, None)
        value, source = saved[name], "tools file"
    problem = setting_problem(name, value)
    return Setting(None if problem else value, source, problem)


def set_setting(path: Path, name: str, value: str) -> Violation | None:
    problem = setting_problem(name, value)
    if problem is not None:
        return Violation(_RULE, problem)
    saved = read_tools_file(path)
    if isinstance(saved, Violation):
        return saved
    return _write_tools_file(path, {**saved, name: value})


def remove_setting(path: Path, name: str) -> bool | Violation:
    """True when removed, False when it was not saved (nothing is written then)."""
    saved = read_tools_file(path)
    if isinstance(saved, Violation):
        return saved
    if name not in saved:
        return False
    del saved[name]
    return _write_tools_file(path, saved) or True


def _write_tools_file(path: Path, values: Mapping[str, str]) -> Violation | None:
    """Atomic write: a 0600 temp file in the same directory, then `os.replace`."""
    temp_name: str | None = None
    text = "".join(f"{n}={quote_key_value(values[n])}\n" for n in SETTING_NAMES if n in values)
    try:
        os.makedirs(path.parent, mode=0o700, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=".tools-", suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
        temp_name = None
        return None
    except OSError:
        return Violation(_RULE, f"could not write tools file {path}")
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
