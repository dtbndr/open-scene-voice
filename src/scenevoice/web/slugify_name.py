import re
import unicodedata

_MAX = 64
_WINDOWS_RESERVED = frozenset(
    {"con", "prn", "aux", "nul"} | {f"com{i}" for i in range(1, 10)} | {f"lpt{i}" for i in range(1, 10)}
)


def slugify_name(name: str) -> str:
    """The project id for a creator's name: ASCII lowercase words joined by `-`, at most 64 characters."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_name).strip("-")
    result = slug[:_MAX].strip("-") or "untitled"
    if result in _WINDOWS_RESERVED:
        return f"{result}-project"[:_MAX]
    return result
