"""P1 tests for /api/catalog custom_voices, voices_lock serialization, and cloning_by_model metadata (WS79 Slice A1)."""

from __future__ import annotations

import io
import json
import sys
import threading
import time
import wave
from pathlib import Path
from typing import Any

import pytest

from scenevoice.voices import add_voice
from scenevoice.web.get_catalog import get_catalog
from scenevoice.web.request import Request
from scenevoice.web.tools_cache import CachedTool, ToolsCache


def _wav_2s() -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x00\x10" * 48000)
    return buf.getvalue()


def _wait_until(predicate: Any, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_p1_catalog_exposes_sorted_custom_voices_single_scan_and_degrades_on_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    # P1: GET /api/catalog returns top-level sorted custom_voices from a single list_voices call per request,
    # and degrades cleanly to [] when the Voice Library is unreadable.
    voices_root = tmp_path / "voices"
    env = {"SCENEVOICE_VOICES_DIR": str(voices_root)}
    wav_path = tmp_path / "ref.wav"
    wav_path.write_bytes(_wav_2s())
    add_voice("zeta", wav_path, name="Zeta Voice", source="upload", env=env)
    add_voice("alpha", wav_path, name="Alpha Voice", source="design", env=env)

    import scenevoice.web.get_catalog as catalog_mod

    real_list_voices = catalog_mod.list_voices
    calls = 0

    def spy_list_voices(e: Any) -> Any:
        nonlocal calls
        calls += 1
        return real_list_voices(e)

    monkeypatch.setattr(catalog_mod, "list_voices", spy_list_voices)
    resp = get_catalog(env, tools_cache=None)["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
    assert resp.status == 200
    body = json.loads(resp.body)
    assert calls == 1
    assert body["custom_voices"] == [
        {"slug": "alpha", "name": "Alpha Voice", "source": "design", "duration_s": 2.0, "elevenlabs": None},
        {"slug": "zeta", "name": "Zeta Voice", "source": "upload", "duration_s": 2.0, "elevenlabs": None},
    ]

    # Degrades to [] when voices dir is corrupt.
    bad_voices = tmp_path / "corrupt_file"
    bad_voices.write_text("not a dir", encoding="utf-8")
    resp_err = get_catalog({"SCENEVOICE_VOICES_DIR": str(bad_voices)}, tools_cache=None)["/api/catalog"]["GET"](
        Request("GET", "/api/catalog")
    )
    assert resp_err.status == 200
    assert json.loads(resp_err.body)["custom_voices"] == []


def test_p1_catalog_acquires_voices_lock_around_list_voices_only(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    # P1: GET /api/catalog acquires voices_lock around list_voices(env) while keeping tools_cache work outside it.
    env = {"SCENEVOICE_VOICES_DIR": str(tmp_path / "voices")}
    cache = ToolsCache(cwd=tmp_path, env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    voices_lock = threading.Lock()
    lock_states: dict[str, bool] = {}

    import scenevoice.web.get_catalog as catalog_mod

    real_list = catalog_mod.list_voices
    real_snap = cache.starter_snapshot

    def spy_list(e: Any) -> Any:
        lock_states["in_list_voices"] = voices_lock.locked()
        return real_list(e)

    def spy_snap() -> Any:
        lock_states["in_starter_snapshot"] = voices_lock.locked()
        return real_snap()

    monkeypatch.setattr(catalog_mod, "list_voices", spy_list)
    monkeypatch.setattr(cache, "starter_snapshot", spy_snap)

    try:
        resp = get_catalog(env, tools_cache=cache, voices_lock=voices_lock)["/api/catalog"]["GET"](
            Request("GET", "/api/catalog")
        )
        assert resp.status == 200
        assert lock_states == {"in_list_voices": True, "in_starter_snapshot": False}
    finally:
        cache.shutdown()


def test_p1_catalog_emits_cloning_by_model_for_local_and_local_http(tmp_path: Path):
    # P1: /api/catalog always emits local-pocket="only" (even uninstalled or checking),
    # adds local-custom="only" only when custom supports cloning, and emits local-http="both".
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        "SCENEVOICE_VOICES_DIR": str(tmp_path / "voices"),
    }

    # 1. No tools_cache (uninstalled): local-pocket="only" and local-http="both" still present.
    body_none = json.loads(
        get_catalog(env, tools_cache=None)["/api/catalog"]["GET"](Request("GET", "/api/catalog")).body
    )
    assert body_none["providers"]["local"].get("cloning_by_model") == {"local-pocket": "only"}
    assert body_none["providers"]["local_http"].get("cloning_by_model") == {"local-http": "both"}

    # 2. Checking state: local-pocket="only" still present.
    stub = tmp_path / "stub_cli.py"
    payload_file = tmp_path / "payload.json"
    stub.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "tool = args[args.index('--tool') + 1]\n"
        "if tool == 'scenevoice-local':\n"
        f"    print(Path({str(payload_file)!r}).read_text(encoding='utf-8'))\n"
        "    raise SystemExit(0)\n"
        "print(json.dumps({'path': '/tmp/t.env', 'tools': [{'name': tool, 'available': False, 'path': None, 'message': 'no'}], 'settings': []}))\n",
        encoding="utf-8",
    )
    cache = ToolsCache(cwd=tmp_path, env=env, prefix=[sys.executable, str(stub)])
    try:
        with cache._lock:
            cache._tools["scenevoice-local"] = CachedTool("checking")
        body_checking = json.loads(
            get_catalog(env, tools_cache=cache)["/api/catalog"]["GET"](Request("GET", "/api/catalog")).body
        )
        assert body_checking["providers"]["local"]["cloning_by_model"] == {"local-pocket": "only"}

        # 3. Custom model with supports_cloning=True -> local-custom="only" added.
        payload_file.write_text(
            json.dumps(
                {
                    "path": "/tmp/t.env",
                    "tools": [
                        {
                            "name": "scenevoice-local",
                            "available": True,
                            "path": "/bin/scenevoice-local",
                            "message": None,
                            "models": [],
                            "espeak_ready": False,
                            "asr_ready": False,
                            "custom_model": {
                                "id": "my-pocket",
                                "pack": None,
                                "model_type": "pocket",
                                "speakers": [],
                                "default_speaker": None,
                                "supports_cloning": True,
                                "requires_espeak": False,
                            },
                            "custom_error": None,
                        }
                    ],
                    "settings": [],
                }
            ),
            encoding="utf-8",
        )
        cache.start_check(["scenevoice-local"])
        assert _wait_until(lambda: cache.tool_state("scenevoice-local") == "ready")
        body_custom_clone = json.loads(
            get_catalog(env, tools_cache=cache)["/api/catalog"]["GET"](Request("GET", "/api/catalog")).body
        )
        assert body_custom_clone["providers"]["local"]["cloning_by_model"] == {
            "local-pocket": "only",
            "local-custom": "only",
        }
    finally:
        cache.shutdown()


def test_p1_catalog_emits_openrouter_cloning_metadata_from_provider_spec(tmp_path: Path):
    # P1: GET /api/catalog derives cloning_by_model and custom_model_cloning from ProviderSpec:
    # openrouter exposes cloning_by_model={"fish-audio/s3-pro": "only"} and custom_model_cloning="both"
    # while keeping voices_by_model/default_voices_by_model Gemini-only; providers with custom_model_cloning=None omit the key.
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        "SCENEVOICE_VOICES_DIR": str(tmp_path / "voices"),
    }
    body = json.loads(
        get_catalog(env, tools_cache=None)["/api/catalog"]["GET"](Request("GET", "/api/catalog")).body
    )
    providers = body["providers"]
    or_entry = providers["openrouter"]
    assert or_entry["models"] == [
        "google/gemini-3.8-flash-tts",
        "google/gemini-3.8-flash-lite-tts",
        "fish-audio/s3-pro",
    ]
    assert or_entry["cloning_by_model"] == {"fish-audio/s3-pro": "only"}
    assert or_entry["custom_model_cloning"] == "both"
    assert set(or_entry["voices_by_model"]) == {
        "google/gemini-3.8-flash-tts",
        "google/gemini-3.8-flash-lite-tts",
    }
    assert set(or_entry["default_voices_by_model"]) == {
        "google/gemini-3.8-flash-tts",
        "google/gemini-3.8-flash-lite-tts",
    }
    for pid in ("deepgram", "elevenlabs", "local", "local_http"):
        assert "custom_model_cloning" not in providers[pid]
    assert "cloning_by_model" not in providers["deepgram"]


def test_p1_catalog_emits_elevenlabs_cloning_and_custom_voice_link_state(tmp_path: Path):
    # P1: GET /api/catalog emits providers["elevenlabs"]["cloning_by_model"] for both ElevenLabs models
    # and custom_voices[i]["elevenlabs"] with {voice_id, ref_sha256, stale} when linked else None.
    from scenevoice.voices import ElevenLabsVoiceLink, set_voice_elevenlabs

    voices_root = tmp_path / "voices"
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        "SCENEVOICE_VOICES_DIR": str(voices_root),
    }
    wav_path = tmp_path / "ref.wav"
    wav_path.write_bytes(_wav_2s())
    add_voice("alpha", wav_path, name="Alpha", source="upload", env=env)
    rec_beta = add_voice("beta", wav_path, name="Beta", source="design", env=env)
    add_voice("gamma", wav_path, name="Gamma", source="upload", env=env)
    set_voice_elevenlabs("beta", ElevenLabsVoiceLink("el_beta", rec_beta.sha256), env=env)
    set_voice_elevenlabs("gamma", ElevenLabsVoiceLink("el_gamma", "0" * 64), env=env)

    body = json.loads(
        get_catalog(env, tools_cache=None)["/api/catalog"]["GET"](Request("GET", "/api/catalog")).body
    )
    assert body["providers"]["elevenlabs"].get("cloning_by_model") == {
        "eleven_flash_v2_5": "both",
        "eleven_v4": "both",
    }
    by_slug = {item["slug"]: item for item in body["custom_voices"]}
    assert by_slug["alpha"]["elevenlabs"] is None
    assert by_slug["beta"]["elevenlabs"] == {
        "voice_id": "el_beta",
        "ref_sha256": rec_beta.sha256,
        "stale": False,
    }
    assert by_slug["gamma"]["elevenlabs"] == {
        "voice_id": "el_gamma",
        "ref_sha256": "0" * 64,
        "stale": True,
    }


def test_p1_catalog_emits_markup_by_model_for_every_provider_including_local(tmp_path: Path):
    # P1: GET /api/catalog attaches markup_by_model for every model in spec.models across all providers
    # (both the local return branch and non-local providers), matching model_markup_capabilities(model).
    from scenevoice.markup import model_markup_capabilities
    from scenevoice.synth import PROVIDERS

    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        "SCENEVOICE_VOICES_DIR": str(tmp_path / "voices"),
    }
    body = json.loads(
        get_catalog(env, tools_cache=None)["/api/catalog"]["GET"](Request("GET", "/api/catalog")).body
    )
    providers = body["providers"]
    for spec in PROVIDERS:
        expected = {
            model: {
                "native_pauses": (caps := model_markup_capabilities(model)).native_pauses,
                "cues": list(caps.cues),
                "spans": list(caps.spans),
            }
            for model in spec.models
        }
        assert providers[spec.id].get("markup_by_model") == expected
