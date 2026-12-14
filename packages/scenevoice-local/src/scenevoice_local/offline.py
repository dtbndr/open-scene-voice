"""Offline environment enforcement and client-input error type."""

from __future__ import annotations

import os

OFFLINE_ENV_VARS: tuple[str, ...] = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE")


class ClientInputError(ValueError):
    """Raised when caller-supplied TTS or ASR input is invalid (maps to HTTP 400)."""


def enforce_offline_env() -> None:
    """Force Hugging Face / Transformers libraries into strict offline mode."""
    for name in OFFLINE_ENV_VARS:
        os.environ[name] = "1"
