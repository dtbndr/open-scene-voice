"""Web server side of local providers (Local HTTP): the catalog's capability and installed fields, and the listen estimate."""


import pytest
from record_helper import (
    eleven_entry,
    local_http_entry,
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


def local_http(n, **options):
    return local_http_entry(n, WAVS[n], **options)


def eleven(n):
    return eleven_entry(n, WAVS[n], BODIES[n])


# Paid call without confirm (P0 named criterion): the estimate is never below what an explicit --aligner openrouter
# sends to OpenRouter, local-voice scenes included (they count whenever route_record leaves them unrouted).
@pytest.mark.parametrize(
    ("name", "entries", "expected"),
    [
        ("all-local-no-characters-counts-every-scene", [local_http(n) for n in BODIES], 3),
        ("local-sha-mismatch-keeps-the-upper-bound", [local_http(1), local_http(2, sha256="f" * 64), local_http(3)], 3),
        ("local-missing-entry-keeps-the-upper-bound", [local_http(1), local_http(3)], 3),
        ("local-http-all-scenes", [local_http(1), local_http(2), local_http(3)], 3),
        ("mixed-local-and-elevenlabs-counts-only-the-local-scenes", [local_http(1), eleven(2), local_http(3)], 2),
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
    assert estimate(tmp_path, [local_http_entry(7, b"x"), local_http_entry(8, b"y")]) == 3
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
            "HOME": str(tmp_path),
        }
    )
    assert list(providers) == ["openrouter", "deepgram", "elevenlabs", "local", "local_http"]
    local_spec = providers["local_http"]
    assert local_spec["env_names"] == [] and local_spec["voices"] is None
    assert "accepts_language" not in local_spec and local_spec["accepts_instruction"] is True
    assert local_spec["installed"] == {"local-http": False}  # P1: per model
    assert {key: spec["id"] for key, spec in providers.items()} == {key: key for key in providers}  # P1: the UI identifies providers by id
    assert "accepts_language" not in providers["elevenlabs"] and providers["elevenlabs"]["installed"] is None
