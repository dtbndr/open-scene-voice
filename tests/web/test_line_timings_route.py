import hashlib
import json
import os
from dataclasses import replace

import pytest
from project_routes_helper import make_project_routes
from web_http_helper import make_request

from scenevoice.web import TimingsRead, get_timings, read_line_timings

SHA = "a" * 64


def sha(data):
    return hashlib.sha256(data).hexdigest()


def get(project):
    response = get_timings(lambda: project.parent, "p", None)(make_request("GET", "/api/projects/p/timings"))
    return response.status, json.loads(response.body)


def test_only_a_scene_whose_timings_match_its_wav_returns_lines(tmp_path):
    # P1 (the highlight never lies): fresh scene 1 keeps its lines and a null start; stale scene 2 and unvoiced scene 3 return none.
    project = tmp_path.resolve() / "ws" / "p"
    (project / "audio").mkdir(parents=True)
    (project / "audio" / "001.wav").write_bytes(b"one")
    (project / "audio" / "002.wav").write_bytes(b"two-after-a-redo")
    def entry(ordinal, digest):
        return {"ordinal": ordinal, "sha256": digest, "lines": [{"text": "Hi.", "start_ms": 0}, {"text": "Dropped.", "start_ms": None}]}

    document = {"scenes": [entry(1, sha(b"one")), entry(2, sha(b"two")), entry(3, sha(b"three"))]}
    (project / "line_timings.json").write_text(json.dumps(document))
    assert get(project) == (
        200,
        {"scenes": [{"ordinal": 1, "lines": [{"text": "Hi.", "start_ms": 0}, {"text": "Dropped.", "start_ms": None}]}]},
    )


def test_the_route_carries_the_first_word_flag_p0_so_review_can_badge_a_late_marker(tmp_path):
    project = tmp_path.resolve() / "ws" / "p"
    (project / "audio").mkdir(parents=True)
    (project / "audio" / "001.wav").write_bytes(b"one")
    lines = [{"text": "Late.", "start_ms": 7, "first_word_unheard": True}]
    document = {"scenes": [{"ordinal": 1, "sha256": sha(b"one"), "lines": lines}]}
    (project / "line_timings.json").write_text(json.dumps(document))
    assert get(project) == (200, {"scenes": [{"ordinal": 1, "lines": lines}]})


def line(**fields):
    return {"scenes": [{"ordinal": 1, "sha256": SHA, "lines": [{"text": "Hi.", **fields}]}]}


@pytest.mark.parametrize(
    "document",
    [
        pytest.param(line(), id="start-ms-missing"),
        pytest.param(line(start_ms=-1), id="start-ms-negative"),
        pytest.param(line(start_ms=True), id="start-ms-bool"),
        pytest.param(line(start_ms="0"), id="start-ms-not-int"),
        pytest.param({"scenes": [{"ordinal": 1, "sha256": SHA, "lines": [{"text": "\ud800", "start_ms": 0}]}]}, id="text-not-utf8"),
    ],
)
def test_a_line_that_breaks_the_pack_line_rules_makes_the_file_unreadable(tmp_path, document):
    # P1: the web reader adopts parse_line_timings' line rules, so Review never plays what pack would refuse.
    (tmp_path / "line_timings.json").write_text(json.dumps(document))
    assert read_line_timings(tmp_path, None) == TimingsRead("unreadable")


def test_unknown_keys_are_ignored_as_the_pack_parser_does(tmp_path):
    document = {"scenes": [{"ordinal": 1, "sha256": SHA, "extra": 1, "lines": [{"text": "Hi.", "start_ms": 5, "x": 1}]}], "note": "n"}
    (tmp_path / "line_timings.json").write_text(json.dumps(document))
    assert read_line_timings(tmp_path, None).lines == {1: (("Hi.", 5, False),)}


def test_the_timings_route_is_registered_and_refuses_a_project_that_is_a_link_out(tmp_path):
    # Security criterion: read outside the project or workspace. Same guard as the beats and marks routes.
    root = tmp_path.resolve() / "ws"
    outside = tmp_path.resolve() / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "line_timings.json").write_text(json.dumps(line(start_ms=0)))
    os.symlink(outside, root / "p")
    table = make_project_routes(root_getter=lambda: root)
    response = table["/api/projects/p/timings"]["GET"](replace(make_request("GET", "/api/projects/p/timings")))
    assert (response.status, json.loads(response.body)["error"]["kind"]) == (404, "not_found")
