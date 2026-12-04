import hashlib
import json
import os
import threading
from dataclasses import replace

from project_routes_helper import make_project_routes
from web_http_helper import make_request

from scenevoice.web import get_marks, post_marks, serve_audio

HEARD = b"RIFF-the-take-the-user-played"
REVOICED = b"RIFF-the-take-made-after-a-redo"
SCENE = 1


def sha(data):
    return hashlib.sha256(data).hexdigest()


def play(project, version):
    handler = serve_audio(lambda: project.parent, "p", "001.wav", None)
    return handler(replace(make_request("GET", "/api/projects/p/audio/001.wav"), query=f"sha256={version}"))


def mark(project, version):
    handler = post_marks(lambda: project.parent, "p", None, threading.Lock())
    return handler(replace(make_request("POST", "/api/projects/p/marks"), json_body={"ordinal": SCENE, "sha256": version}))


def marked(project):
    return json.loads(get_marks(lambda: project.parent, "p", None)(make_request("GET", "/api/projects/p/marks")).body)["ordinals"]


def kind(response):
    return (response.status, json.loads(response.body)["error"]["kind"])


def test_a_re_voiced_scene_the_user_has_not_heard_must_not_read_as_reviewed(tmp_path):
    # P1 (Review is done only for audio the user played): the take is replaced between play and mark, and after a mark.
    project = tmp_path.resolve() / "ws" / "p"
    (project / "audio").mkdir(parents=True)
    wav = project / "audio" / "001.wav"
    wav.write_bytes(HEARD)
    assert play(project, sha(HEARD)).status == 200
    assert mark(project, sha(HEARD)).status == 200
    assert marked(project) == [SCENE]

    wav.write_bytes(REVOICED)  # a redo lands: the saved mark is for audio that is gone
    assert marked(project) == []
    assert kind(play(project, sha(HEARD))) == (409, "changed")  # the player's old URL is refused, not served
    assert kind(mark(project, sha(HEARD))) == (409, "changed")  # a mark for the take it played is refused
    assert marked(project) == []
    assert mark(project, sha(REVOICED)).status == 200  # the new take, once heard, can be marked
    assert marked(project) == [SCENE]


def test_a_mark_cannot_write_outside_the_project_even_through_a_symlinked_project_folder(tmp_path):
    # Security criterion: write outside the project. The marks file is written only into a real project directory.
    root = tmp_path.resolve() / "ws"
    outside = tmp_path.resolve() / "outside"
    root.mkdir()
    outside.mkdir()
    os.symlink(outside, root / "p")
    table = make_project_routes(root_getter=lambda: root)
    path = "/api/projects/p/marks"
    post = replace(make_request("POST", path), json_body={"ordinal": SCENE, "sha256": sha(HEARD)})
    assert kind(table[path]["POST"](post)) == (404, "not_found")
    assert list(outside.iterdir()) == []
    assert "/api/projects/../marks" not in table
