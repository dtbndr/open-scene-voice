"""Web server side of local providers (Piper / HF TTS): the catalog's capability and installed fields, and the listen estimate."""


import pytest
from record_helper import (
    eleven_entry,
    gemini_entry,
    hf_tts_entry,
    piper_entry,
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


def piper(n, **options):
    return piper_entry(n, WAVS[n], **options)


def gemini(n):
    return gemini_entry(n, WAVS[n])


def eleven(n):
    return eleven_entry(n, WAVS[n], BODIES[n])


# Paid call without confirm (P0 named criterion): the estimate is never below what an explicit --aligner openrouter
# sends to OpenRouter, local-voice scenes included (they count whenever route_record leaves them unrouted).
@pytest.mark.parametrize(
    ("name", "entries", "expected"),
    [
        ("all-local-no-characters-counts-every-scene", [piper(n) for n in BODIES], 3),
        ("local-sha-mismatch-keeps-the-upper-bound", [piper(1), piper(2, sha256="f" * 64), piper(3)], 3),
        ("local-missing-entry-keeps-the-upper-bound", [piper(1), piper(3)], 3),
        ("mixed-local-and-gemini-counts-every-scene", [piper(1), gemini(2), piper(3)], 3),
        ("mixed-local-and-elevenlabs-counts-only-the-local-scenes", [piper(1), eleven(2), piper(3)], 2),
    ],
)
def test_paid_call_without_confirm_listen_scenes_follows_route_record_for_local(tmp_path, name, entries, expected):
    assert estimate(tmp_path, entries) == expected
    routed = route_record(
        [PlanScene(n, f"T{n}", body) for n, body in BODIES.items()], [SceneWav(WAVS[n], 1) for n in BODIES], tmp_path
    )
    if not isinstance(routed, str):
        assert expected == sum(route is None for n, route in zip(BODIES, routed.routes, strict=True))


def test_paid_call_without_confirm_an_unmatched_local_record_counts_every_scene(tmp_path):
    # route_record takes the all-None route when no entry matches a plan ordinal, so every scene may reach OpenRouter.
    assert estimate(tmp_path, [piper_entry(7, b"x"), piper_entry(8, b"y")]) == 3
    routed = route_record(
        [PlanScene(n, f"T{n}", body) for n, body in BODIES.items()], [SceneWav(WAVS[n], 1) for n in BODIES], tmp_path
    )
    assert not isinstance(routed, str) and all(route is None for route in routed.routes) and routed.local == ()


def catalog(environ):
    from scenevoice.web.get_catalog import get_catalog

    response = get_catalog(environ)["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
    import json

    return json.loads(response.body)["providers"]


def test_the_catalog_lists_local_providers_keyless_with_voices_capabilities_and_not_installed_in_an_empty_cache(tmp_path):
    providers = catalog(
        {
            "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
            "HF_HUB_CACHE": str(tmp_path / "hf"),
            "HOME": str(tmp_path),
        }
    )
    assert list(providers) == ["vertex", "elevenlabs", "piper", "hf_tts", "local_http"]
    piper_spec = providers["piper"]
    assert piper_spec["env_names"] == [] and piper_spec["voices"] == []
    assert (piper_spec["accepts_language"], piper_spec["accepts_instruction"]) == (False, False)
    assert piper_spec["installed"] == {"piper": False}  # P1: per model
    assert providers["hf_tts"]["installed"] == {"hf-tts": False} and providers["hf_tts"]["voices"] is None
    assert {key: spec["id"] for key, spec in providers.items()} == {key: key for key in providers}  # P1: the UI identifies providers by id
    assert providers["vertex"]["accepts_language"] is True and providers["vertex"]["installed"] is None
    assert providers["elevenlabs"]["accepts_language"] is False and providers["elevenlabs"]["installed"] is None


def test_paid_call_without_confirm_an_hf_tts_record_is_listened_like_any_voice(tmp_path):
    # HF TTS scenes count for an explicit hosted aligner, same as Piper
    assert estimate(tmp_path, [hf_tts_entry(n, WAVS[n]) for n in BODIES]) == 3
    assert estimate(tmp_path, [hf_tts_entry(1, WAVS[1]), gemini(2), hf_tts_entry(3, WAVS[3])]) == 3
