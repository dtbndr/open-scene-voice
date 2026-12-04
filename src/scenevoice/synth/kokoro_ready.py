"""Is Kokoro usable here? Decided before any output file is written."""

from collections.abc import Mapping

from scenevoice.tools.kokoro import find_kokoro


def kokoro_not_ready(environ: Mapping[str, str], model: str) -> str | None:
    """The plain sentence naming what is missing, or None when Kokoro can run (one model, so `model` is unused)."""
    found = find_kokoro(environ)
    return found if isinstance(found, str) else None
