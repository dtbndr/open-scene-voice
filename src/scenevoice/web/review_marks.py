import json
import re
import threading
from collections.abc import Callable
from pathlib import Path

from .error_envelope import error_envelope
from .hash_wav import hash_wav
from .json_response import json_response
from .project_dir import project_dir
from .read_json_file import read_json_file
from .regular_file import regular_file
from .request import Request
from .response import Response
from .route_table import Handler
from .scan_audio import scan_audio
from .with_root import with_root
from .workspace_error import WorkspaceError
from .write_file_atomic import write_file_atomic

MARKS_NAME = "review_marks.json"  # a plain constant name; not in PACK_OUTPUTS, so it is never packed
MARKS_CAP = 1024 * 1024
NOT_FOUND = "That project does not exist."
NEEDS_MARK = "Send the scene number and the audio version."
CHANGED = "This scene was voiced again. Play it again before you mark it."
_SHA256 = re.compile(r"[0-9a-f]{64}")


def _stored(directory: Path, key_file: Path | None) -> dict[int, str]:
    read = read_json_file(directory, MARKS_NAME, MARKS_CAP, key_file)
    if read.state != "ok" or not isinstance(read.value, dict):
        return {}
    return {int(key): value for key, value in read.value.items() if key.isdigit() and isinstance(value, str)}


def get_marks(root_getter: Callable[[], Path], project_id: str, key_file: Path | None) -> Handler:
    """GET /api/projects/{id}/marks: the ordinals marked "Sounds good" for the audio that is on disk now.

    A mark counts only while its stored sha256 is the scene's current WAV hash, so a re-voiced scene reads as unmarked.
    """

    def handle(request: Request) -> Response:
        def use(root: Path) -> Response:
            directory = project_dir(root, project_id)
            if directory is None:
                return error_envelope("not_found", NOT_FOUND)
            current = scan_audio(directory, key_file).hashes
            heard = [ordinal for ordinal, digest in _stored(directory, key_file).items() if current.get(ordinal) == digest]
            return json_response(200, {"ordinals": sorted(heard)})

        return with_root(root_getter, use)

    return handle


def post_marks(root_getter: Callable[[], Path], project_id: str, key_file: Path | None, lock: threading.Lock) -> Handler:
    """POST /api/projects/{id}/marks with {"ordinal": int, "sha256": str[, "marked": false]}: store or clear one mark.

    The sha256 is the version of the audio the player was given. A mark for anything but the scene's current WAV is
    409 `changed` and stores nothing. Marks stay available during jobs: only the file's read-modify-write is locked.
    """

    def handle(request: Request) -> Response:
        body = request.json_body
        ordinal = body.get("ordinal") if isinstance(body, dict) else None
        sha256 = body.get("sha256") if isinstance(body, dict) else None
        value = body.get("marked", True) if isinstance(body, dict) else None
        if type(ordinal) is not int or ordinal < 1 or not isinstance(sha256, str) or _SHA256.fullmatch(sha256) is None:
            return error_envelope("bad_request", NEEDS_MARK)
        if not isinstance(value, bool):
            return error_envelope("bad_request", NEEDS_MARK)

        def use(root: Path) -> Response:
            directory = project_dir(root, project_id)
            if directory is None:
                return error_envelope("not_found", NOT_FOUND)
            path = regular_file(directory, "audio", f"{ordinal:03d}.wav", key_file=key_file)
            if value and (path is None or hash_wav(path, key_file) != sha256):
                return error_envelope("changed", CHANGED)
            with lock:
                marks = _stored(directory, key_file)
                if value:
                    marks[ordinal] = sha256
                else:
                    marks.pop(ordinal, None)
                try:
                    write_file_atomic(directory, MARKS_NAME, json.dumps({str(k): v for k, v in marks.items()}).encode(), key_file)
                except WorkspaceError as error:
                    return error_envelope("bad_request", str(error))
            return json_response(200, {"saved": True})

        return with_root(root_getter, use)

    return handle
