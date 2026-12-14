"""OS data-directory precedence, layout helpers, config I/O, and espeak check."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path, PurePosixPath
from typing import Any

ESPEAK_MARKER_FILES: tuple[str, ...] = ("phontab", "phonindex", "phondata")
ESPEAK_MAX_PATH_LEN: int = 140
APP_DIR_NAME: str = "scenevoice-local"


def resolve_data_dir(
    cli_data_dir: str | Path | None = None,
    *,
    env: Mapping[str, str] | None = None,
    platform: str | None = None,
    home: Path | None = None,
) -> Path:
    """Resolve the scenevoice-local data directory using OS precedence rules."""
    if cli_data_dir is not None and str(cli_data_dir).strip():
        return Path(cli_data_dir).expanduser()

    environ = os.environ if env is None else env
    env_override = environ.get("SCENEVOICE_LOCAL_DATA_DIR", "").strip()
    if env_override:
        return Path(env_override).expanduser()

    plat = sys.platform if platform is None else platform
    home_dir = Path.home() if home is None else home

    if plat == "win32":
        local_app_data = environ.get("LOCALAPPDATA", "").strip()
        if local_app_data:
            return Path(local_app_data) / APP_DIR_NAME
        return home_dir / "AppData" / "Local" / APP_DIR_NAME

    xdg = environ.get("XDG_DATA_HOME", "").strip()
    if xdg and PurePosixPath(xdg).is_absolute():
        return Path(xdg) / APP_DIR_NAME
    return home_dir / ".local" / "share" / APP_DIR_NAME


def tts_models_dir(data_dir: Path) -> Path:
    return data_dir / "models" / "tts"


def asr_models_dir(data_dir: Path) -> Path:
    return data_dir / "models" / "asr"


def espeak_data_dir(data_dir: Path) -> Path:
    return data_dir / "espeak-ng-data"


def config_path(data_dir: Path) -> Path:
    return data_dir / "config.json"


def read_config(data_dir: Path) -> dict[str, Any]:
    """Read config.json; returns an empty dict if missing or malformed."""
    path = config_path(data_dir)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_config(data_dir: Path, config: dict[str, Any]) -> Path:
    """Atomically write config.json under data_dir."""
    data_dir.mkdir(parents=True, exist_ok=True)
    target = config_path(data_dir)
    payload = json.dumps(config, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(dir=data_dir, prefix=".config.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


def espeak_ready(data_dir: Path) -> bool:
    """Return True when <data_dir>/espeak-ng-data is a valid non-symlink dir <= 140 chars."""
    edir = espeak_data_dir(data_dir)
    if edir.is_symlink() or not edir.is_dir():
        return False
    if len(str(edir.resolve())) > ESPEAK_MAX_PATH_LEN:
        return False
    return all((edir / marker).is_file() for marker in ESPEAK_MARKER_FILES)
