"""Web server side of Kokoro (WS52 slice G): the catalog's capability and installed fields, and the listen estimate."""


import pytest
from record_helper import (
    eleven_entry,
    gemini_entry,
    kokoro_entry,
    piper_entry,
    qwen_entry,
    write_record,
)

from scenevoice.align.route_record import route_record
from scenevoice.synth import PlanScene, SceneWav
from scenevoice.web import PlannedScene, listen_scenes, read_record
from scenevoice.web.request import Request

BODIES = {1: "Hello there.", 2: "Second scene.", 3: "Third one."}
WAVS = {n: f"wav-{n}".encode() for n in BODIES}


def scenes():
    return tuple(PlannedScene(n, f"T{n}", body) for n, body in BODIES.items())


def estimate(tmp_path, entries):
    from detail_helper import sha

    write_record(tmp_path, *entries)
    return listen_scenes(scenes(), read_record(tmp_path, None), {n: sha(WAVS[n]) for n in BODIES})


def kokoro(n, **options):
    return kokoro_entry(n, WAVS[n], **options)


def gemini(n):
    return gemini_entry(n, WAVS[n])


def eleven(n):
    return eleven_entry(n, WAVS[n], BODIES[n])


# Paid call without confirm (P0 named criterion): the estimate is never below what an explicit --aligner openrouter
# sends to OpenRouter, local-voice scenes included (they count whenever route_record leaves them unrouted).
@pytest.mark.parametrize(
    ("name", "entries", "expected"),
    [
        ("all-kokoro-no-characters-counts-every-scene", [kokoro(n) for n in BODIES], 3),
        ("kokoro-sha-mismatch-keeps-the-upper-bound", [kokoro(1), kokoro(2, sha256="f" * 64), kokoro(3)], 3),
        ("kokoro-missing-entry-keeps-the-upper-bound", [kokoro(1), kokoro(3)], 3),
        ("mixed-kokoro-and-gemini-counts-every-scene", [kokoro(1), gemini(2), kokoro(3)], 3),
        ("mixed-kokoro-and-elevenlabs-counts-only-the-kokoro-scenes", [kokoro(1), eleven(2), kokoro(3)], 2),
    ],
)
def test_paid_call_without_confirm_listen_scenes_follows_route_record_for_kokoro(tmp_path, name, entries, expected):
    assert estimate(tmp_path, entries) == expected
    routed = route_record(
        [PlanScene(n, f"T{n}", body) for n, body in BODIES.items()], [SceneWav(WAVS[n], 1) for n in BODIES], tmp_path
    )
    if not isinstance(routed, str):
        assert expected == sum(route is None for n, route in zip(BODIES, routed.routes, strict=True))


def test_paid_call_without_confirm_an_unmatched_kokoro_record_counts_every_scene(tmp_path):
    # route_record takes the all-None route when no entry matches a plan ordinal, so every scene may reach OpenRouter.
    assert estimate(tmp_path, [kokoro_entry(7, b"x"), kokoro_entry(8, b"y")]) == 3
    routed = route_record(
        [PlanScene(n, f"T{n}", body) for n, body in BODIES.items()], [SceneWav(WAVS[n], 1) for n in BODIES], tmp_path
    )
    assert not isinstance(routed, str) and all(route is None for route in routed.routes) and routed.local == ()


def catalog(environ):
    from scenevoice.web.get_catalog import get_catalog

    response = get_catalog(environ)["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
    import json

    return json.loads(response.body)["providers"]


def test_the_catalog_lists_kokoro_keyless_with_voices_capabilities_and_not_installed_in_an_empty_cache(tmp_path):
    providers = catalog(
        {
            "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
            "HF_HUB_CACHE": str(tmp_path / "hf"),
            "HOME": str(tmp_path),
        }
    )
    assert list(providers) == ["vertex", "elevenlabs", "kokoro", "piper", "qwen"]
    kokoro_spec = providers["kokoro"]
    assert kokoro_spec["env_names"] == [] and kokoro_spec["voices"] == []
    assert (kokoro_spec["accepts_language"], kokoro_spec["accepts_instruction"]) == (False, False)
    assert kokoro_spec["installed"] == {"kokoro": False}  # P1: per model
    assert providers["piper"]["installed"] == {"piper": False} and providers["piper"]["voices"] == []
    assert {key: spec["id"] for key, spec in providers.items()} == {key: key for key in providers}  # P1: the UI tells Kokoro from Piper by id (CHARACTERIZATION: landed in Slice A)
    assert providers["vertex"]["accepts_language"] is True and providers["vertex"]["installed"] is None
    assert providers["elevenlabs"]["accepts_language"] is False and providers["elevenlabs"]["installed"] is None


def test_paid_call_without_confirm_a_piper_record_is_listened_like_any_voice(tmp_path):
    # Piper scenes count for an explicit hosted aligner, same as Kokoro
    assert estimate(tmp_path, [piper_entry(n, WAVS[n]) for n in BODIES]) == 3
    assert estimate(tmp_path, [piper_entry(1, WAVS[1]), gemini(2), piper_entry(3, WAVS[3])]) == 3


def test_paid_call_without_confirm_a_qwen_record_is_listened_like_any_voice(tmp_path):
    # Qwen scenes count for an explicit hosted aligner, same as Kokoro
    assert estimate(tmp_path, [qwen_entry(n, WAVS[n]) for n in BODIES]) == 3
    assert estimate(tmp_path, [qwen_entry(1, WAVS[1]), gemini(2), qwen_entry(3, WAVS[3])]) == 3
