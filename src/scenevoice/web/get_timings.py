from collections.abc import Callable
from pathlib import Path

from .classify_line_markers import classify_line_markers
from .error_envelope import error_envelope
from .json_response import json_response
from .project_dir import project_dir
from .read_line_timings import read_line_timings
from .request import Request
from .response import Response
from .route_table import Handler
from .scan_audio import scan_audio
from .with_root import with_root

NOT_FOUND = "That project does not exist."


def _line(text: str, start: int | None, first_word_unheard: bool) -> dict[str, object]:
    entry: dict[str, object] = {"text": text, "start_ms": start}
    if first_word_unheard:
        entry["first_word_unheard"] = True
    return entry


def get_timings(root_getter: Callable[[], Path], project_id: str, key_file: Path | None) -> Handler:
    """GET /api/projects/{id}/timings: per fresh scene its stored line texts and start times, in order.

    A scene is listed only when `classify_line_markers` calls its entry fresh against the WAV on disk (the one
    freshness rule); a stale, unvoiced or unreadable scene is absent, so Review never highlights against old audio.
    A dropped line keeps `start_ms: null`; `first_word_unheard` is sent only when true. The body is script text only;
    writes nothing.
    """

    def handle(request: Request) -> Response:
        def use(root: Path) -> Response:
            directory = project_dir(root, project_id)
            if directory is None:
                return error_envelope("not_found", NOT_FOUND)
            timings = read_line_timings(directory, key_file)
            hashes = scan_audio(directory, key_file).hashes
            scenes = [
                {"ordinal": ordinal, "lines": [_line(*line) for line in lines]}
                for ordinal, lines in sorted(timings.lines.items())
                if classify_line_markers((ordinal,), timings, hashes)[0] == "fresh"
            ]
            return json_response(200, {"scenes": scenes})

        return with_root(root_getter, use)

    return handle
