"""Is Piper usable here? Decided before any output file is written."""

from collections.abc import Mapping

from scenevoice.tools.piper import find_piper


def piper_not_ready(environ: Mapping[str, str], model: str) -> str | None:
    """The plain sentence naming what is missing, or None when Piper can run (one model, so `model` is unused)."""
    found = find_piper(environ)
    return found if isinstance(found, str) else None
