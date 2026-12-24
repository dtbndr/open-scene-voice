from collections.abc import Mapping
from pathlib import Path

from scenevoice.keys.key_names import KEY_NAMES

_KEYS_FILE_OVERRIDE = "SCENEVOICE_KEYS_FILE"
_TOOLS_FILE_OVERRIDE = "SCENEVOICE_TOOLS_FILE"
_VOICES_DIR_OVERRIDE = "SCENEVOICE_VOICES_DIR"


def child_env(environ: Mapping[str, str]) -> dict[str, str]:
    """Copy of `environ` without the provider key names (denylist); the input is not mutated."""
    return {name: value for name, value in environ.items() if name.upper() not in KEY_NAMES}


def _absolute_override(environ: Mapping[str, str], variable: str) -> dict[str, str]:
    result = dict(environ)
    override = result.get(variable, "")
    if override.strip():
        result[variable] = str(Path(override).absolute())
    return result


def absolute_keys_file(environ: Mapping[str, str]) -> dict[str, str]:
    """Copy of `environ` with a non-blank relative key-file override made absolute against this cwd."""
    return _absolute_override(environ, _KEYS_FILE_OVERRIDE)


def absolute_tools_file(environ: Mapping[str, str]) -> dict[str, str]:
    """Copy of `environ` with a non-blank relative tools-file override made absolute against this cwd."""
    return _absolute_override(environ, _TOOLS_FILE_OVERRIDE)


def absolute_voices_dir(environ: Mapping[str, str]) -> dict[str, str]:
    """Copy of `environ` with a non-blank relative voices-dir override made absolute against this cwd."""
    return _absolute_override(environ, _VOICES_DIR_OVERRIDE)
