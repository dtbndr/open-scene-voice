"""Is Local HTTP usable here? Decided before any output file is written."""

from collections.abc import Mapping

from scenevoice.tools.local_http import find_local_http


def local_http_not_ready(environ: Mapping[str, str], model: str) -> str | None:
    """The plain sentence naming what is missing, or None when Local HTTP is configured (zero network I/O)."""
    found = find_local_http(environ)
    return found if isinstance(found, str) else None
