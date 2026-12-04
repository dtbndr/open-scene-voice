import re
from pathlib import Path

from .read_json_file import read_json_file
from .timings_read import TimingsRead

TIMINGS_CAP = 8 * 1024 * 1024
TIMINGS_NAME = "line_timings.json"
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _lines(raw: object) -> tuple[tuple[str, int | None, bool], ...] | None:
    """The pack line rules (`pack/parse_line_timings.py`): text a UTF-8 string, `start_ms` present, null or an int >= 0.

    `first_word_unheard` is true only for a JSON `true`; anything else reads as false, as in pack.
    """
    if not isinstance(raw, list):
        return None
    lines = []
    for line in raw:
        if not isinstance(line, dict) or "start_ms" not in line:
            return None
        text, start = line.get("text"), line["start_ms"]
        if not isinstance(text, str) or not (start is None or (type(start) is int and start >= 0)):
            return None
        try:
            text.encode("utf-8")
        except UnicodeEncodeError:
            return None
        lines.append((text, start, line.get("first_word_unheard") is True))
    return tuple(lines)


def read_line_timings(directory: Path, key_file: Path | None) -> TimingsRead:
    """`line_timings.json` read bounded (8 MiB): per ordinal the entry's sha256 and its line texts joined by a space.

    Also keeps each scene's (text, start_ms, first_word_unheard) lines. `none` when absent; `unreadable` for any wrong shape, a line that
    breaks the pack line rules, a repeated ordinal, over-cap or malformed content; unknown keys are ignored as pack
    does. One flat pass over the scenes and their lines; nothing is walked recursively.
    """
    read = read_json_file(directory, TIMINGS_NAME, TIMINGS_CAP, key_file)
    if read.state != "ok":
        return TimingsRead(read.state)
    document = read.value
    scenes = document.get("scenes") if isinstance(document, dict) else None
    if not isinstance(scenes, list):
        return TimingsRead("unreadable")
    entries: dict[int, tuple[str, str]] = {}
    per_line: dict[int, tuple[tuple[str, int | None, bool], ...]] = {}
    for scene in scenes:
        if not isinstance(scene, dict) or not {"ordinal", "sha256", "lines"} <= set(scene):
            return TimingsRead("unreadable")
        ordinal, sha256, lines = scene["ordinal"], scene["sha256"], _lines(scene["lines"])
        if type(ordinal) is not int or ordinal in entries or lines is None:
            return TimingsRead("unreadable")
        if not isinstance(sha256, str) or _SHA256.fullmatch(sha256) is None:
            return TimingsRead("unreadable")
        entries[ordinal] = (sha256, " ".join(text for text, *_ in lines))
        per_line[ordinal] = lines
    return TimingsRead("ok", entries, per_line)
