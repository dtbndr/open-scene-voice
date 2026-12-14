"""Shared fixtures isolating scenevoice-local tests from user home data dirs."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_local_data_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Prevent any test from reading or writing ~/.local/share/scenevoice-local."""
    data_dir = tmp_path / "isolated-data-dir"
    monkeypatch.setenv("SCENEVOICE_LOCAL_DATA_DIR", str(data_dir))
    return data_dir
