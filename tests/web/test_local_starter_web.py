"""Web backend tests for `scenevoice-local` starter integration (WS70 slice C)."""

from __future__ import annotations

import json
import sys
import threading
import time
from typing import Any

from tools_helper import fake_tool, tool_env

from scenevoice.web.aligner_ready import aligner_checking, aligner_ready
from scenevoice.web.get_catalog import get_catalog
from scenevoice.web.get_project_detail import get_project_detail
from scenevoice.web.register_tools_routes import register_tools_routes
from scenevoice.web.request import Request
from scenevoice.web.tools_cache import ToolsCache, _parse_starter_model


def _wait_until(predicate: Any, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_p1_tools_cache_parses_and_exposes_starter_metadata_in_view(tmp_path):
    # P1: ToolsCache parses structured starter fields from `tools check --tool scenevoice-local` JSON
    # and exposes exact wire shapes (no internal `path` key on models/custom_model) in view().
    stub = tmp_path / "stub_cli.py"
    payload_file = tmp_path / "payload.json"
    stub.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "if args[:2] == ['tools', 'check']:\n"
        "    tool = args[args.index('--tool') + 1]\n"
        "    if tool == 'scenevoice-local':\n"
        f"        print(Path({str(payload_file)!r}).read_text(encoding='utf-8'))\n"
        "        raise SystemExit(0)\n"
        "    print(json.dumps({'path': '/tmp/t.env', 'tools': [{'name': tool, 'available': False, 'path': None, 'message': 'no'}], 'settings': []}))\n"
        "    raise SystemExit(0)\n",
        encoding="utf-8",
    )

    payload_file.write_text(
        json.dumps(
            {
                "path": "/tmp/t.env",
                "tools": [
                    {
                        "name": "scenevoice-local",
                        "available": True,
                        "path": "/usr/local/bin/scenevoice-local",
                        "message": None,
                        "models": [
                            {
                                "id": "kokoro-en",
                                "pack": "kokoro",
                                "path": "/secret/should-not-leak",
                                "model_type": "kokoro",
                                "speakers": ["af_heart", "am_michael"],
                                "default_speaker": "af_heart",
                            },
                        ],
                        "espeak_ready": True,
                        "asr_ready": False,
                        "custom_model": {
                            "id": "my-vits",
                            "pack": None,
                            "path": "/secret/custom",
                            "model_type": "vits",
                            "speakers": ["speaker_0"],
                            "default_speaker": "speaker_0",
                        },
                        "custom_error": None,
                    }
                ],
                "settings": [],
            }
        ),
        encoding="utf-8",
    )

    cache = ToolsCache(
        cwd=tmp_path,
        env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")},
        prefix=[sys.executable, str(stub)],
    )
    try:
        cache.start_check(["scenevoice-local"])
        assert _wait_until(lambda: cache.tool_state("scenevoice-local") == "ready", timeout=5.0)
        view = cache.view()
        starter = view["tools"][0]
        assert starter == {
            "name": "scenevoice-local",
            "state": "ready",
            "available": True,
            "path": "/usr/local/bin/scenevoice-local",
            "message": None,
            "models": [
                {
                    "id": "kokoro-en",
                    "pack": "kokoro",
                    "model_type": "kokoro",
                    "speakers": ["af_heart", "am_michael"],
                    "default_speaker": "af_heart",
                    "supports_cloning": False,
                    "requires_espeak": True,
                }
            ],
            "espeak_ready": True,
            "asr_ready": False,
            "custom_model": {
                "id": "my-vits",
                "pack": None,
                "model_type": "vits",
                "speakers": ["speaker_0"],
                "default_speaker": "speaker_0",
                "supports_cloning": False,
                "requires_espeak": True,
            },
            "custom_error": None,
        }

        # Non-available result still preserves structured fields (espeak_ready=False, custom_error).
        payload_file.write_text(
            json.dumps(
                {
                    "path": "/tmp/t.env",
                    "tools": [
                        {
                            "name": "scenevoice-local",
                            "available": False,
                            "path": "/usr/local/bin/scenevoice-local",
                            "message": "Invalid SCENEVOICE_LOCAL_TTS_MODEL",
                            "models": [],
                            "espeak_ready": False,
                            "asr_ready": False,
                            "custom_model": None,
                            "custom_error": "missing model.onnx",
                        }
                    ],
                    "settings": [],
                }
            ),
            encoding="utf-8",
        )
        cache.start_check(["scenevoice-local"])
        assert _wait_until(lambda: cache.tool_state("scenevoice-local") == "not_ready", timeout=5.0)
        starter_err = cache.view()["tools"][0]
        assert starter_err["espeak_ready"] is False
        assert starter_err["asr_ready"] is False
        assert starter_err["custom_model"] is None
        assert starter_err["custom_error"] == "missing model.onnx"
    finally:
        cache.shutdown()


def test_p1_catalog_local_starter_per_model_readiness_voices_labels_and_zero_subprocess(tmp_path, monkeypatch):
    # P1: GET /api/catalog reads ToolsCache with zero subprocess calls, always returns voices=[] for local,
    # requires espeak_ready AND pack/custom readiness per model, and exposes voices_by_model/default_voices_by_model/model_labels.
    starter_provider_mod = sys.modules["scenevoice.synth.make_local_starter_provider"]

    def _forbid_probe(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("GET /api/catalog must never spawn probe_local_starter")

    monkeypatch.setattr(starter_provider_mod, "probe_local_starter", _forbid_probe)

    # 1. tools_cache is None, even with scenevoice-local on PATH: zero subprocess, empty maps, all installed=False.
    user_bin = tmp_path / "bin"
    fake_tool(user_bin, "scenevoice-local", "pass")
    env_with_bin = tool_env({"PATH": str(user_bin), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    no_cache_body = json.loads(
        get_catalog(env_with_bin, tools_cache=None)["/api/catalog"]["GET"](Request("GET", "/api/catalog")).body
    )
    assert no_cache_body["aligner_checking"] is False
    assert no_cache_body["local_http_aligner_checking"] is False
    assert no_cache_body["providers"]["local"] == {
        "id": "local",
        "models": ["local-kokoro", "local-kitten", "local-piper", "local-pocket", "local-custom"],
        "env_names": [],
        "voices": [],
        "accepts_custom_model": False,
        "accepts_instruction": False,
        "installed": {
            "local-kokoro": False,
            "local-kitten": False,
            "local-piper": False,
            "local-pocket": False,
            "local-custom": False,
        },
        "checking": False,
        "voices_by_model": {},
        "default_voices_by_model": {},
        "model_labels": {},
        "cloning_by_model": {"local-pocket": "only"},
        "markup_by_model": {
            m: {"native_pauses": False, "cues": [], "spans": []}
            for m in ("local-kokoro", "local-kitten", "local-piper", "local-pocket", "local-custom")
        },
    }

    # 2. tools_cache supplied: test espeak_ready gating, per-model maps, custom label, and dual checking flags.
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

    cache = ToolsCache(
        cwd=tmp_path,
        env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")},
        prefix=[sys.executable, str(stub)],
    )
    handler = get_catalog(env_with_bin, tools_cache=cache)["/api/catalog"]["GET"]
    try:
        # Packs present but espeak_ready=False -> every TTS model installed is False.
        payload_file.write_text(
            json.dumps(
                {
                    "path": "/tmp/t.env",
                    "tools": [
                        {
                            "name": "scenevoice-local",
                            "available": False,
                            "path": "/bin/scenevoice-local",
                            "message": "espeak missing",
                            "models": [
                                {
                                    "id": "kokoro-en",
                                    "pack": "kokoro",
                                    "model_type": "kokoro",
                                    "speakers": ["af_heart"],
                                    "default_speaker": "af_heart",
                                }
                            ],
                            "espeak_ready": False,
                            "asr_ready": False,
                            "custom_model": None,
                            "custom_error": None,
                        }
                    ],
                    "settings": [],
                }
            ),
            encoding="utf-8",
        )
        cache.start_check(["scenevoice-local"])
        assert _wait_until(lambda: cache.tool_state("scenevoice-local") == "not_ready", timeout=5.0)
        cat_no_espeak = json.loads(handler(Request("GET", "/api/catalog")).body)["providers"]["local"]
        assert cat_no_espeak["voices"] == []
        assert cat_no_espeak["installed"] == {
            "local-kokoro": False,
            "local-kitten": False,
            "local-piper": False,
            "local-pocket": False,
            "local-custom": False,
        }

        # espeak_ready=True with kokoro + custom model -> exact installed/voices_by_model/default_voices_by_model/model_labels.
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
                            "models": [
                                {
                                    "id": "kokoro-en",
                                    "pack": "kokoro",
                                    "model_type": "kokoro",
                                    "speakers": ["af_heart", "bf_emma"],
                                    "default_speaker": "af_heart",
                                }
                            ],
                            "espeak_ready": True,
                            "asr_ready": False,
                            "custom_model": {
                                "id": "narrator-v1",
                                "pack": None,
                                "model_type": "vits",
                                "speakers": ["s0"],
                                "default_speaker": "s0",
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
        assert _wait_until(lambda: cache.tool_state("scenevoice-local") == "ready", timeout=5.0)
        cat_ready = json.loads(handler(Request("GET", "/api/catalog")).body)["providers"]["local"]
        assert cat_ready["voices"] == []
        assert cat_ready["installed"] == {
            "local-kokoro": True,
            "local-kitten": False,
            "local-piper": False,
            "local-pocket": False,
            "local-custom": True,
        }
        assert cat_ready["voices_by_model"] == {
            "local-kokoro": ["af_heart", "bf_emma"],
            "local-custom": ["s0"],
        }
        assert cat_ready["default_voices_by_model"] == {
            "local-kokoro": "af_heart",
            "local-custom": "s0",
        }
        assert cat_ready["model_labels"] == {
            "local-kokoro": "Local \u2014 Kokoro",
            "local-kitten": "Local \u2014 Kitten",
            "local-piper": "Local \u2014 Piper",
            "local-pocket": "Local \u2014 Pocket (Clone)",
            "local-custom": "Local \u2014 Custom (narrator-v1)",
        }
    finally:
        cache.shutdown()


def test_p1_aligner_ready_decouples_starter_asr_from_espeak_and_local_http(tmp_path):
    # P1: aligner_ready checks starter asr_ready ONLY (not espeak_ready, not generic available, not local-http-asr),
    # and GET /api/projects/{id} exposes both aligner_ready/aligner_checking and local_http_aligner_ready/local_http_aligner_checking.
    ws = tmp_path / "ws"
    (ws / "p").mkdir(parents=True)
    launch = tmp_path / "launch"
    launch.mkdir(mode=0o700)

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

    env = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}
    cache = ToolsCache(cwd=tmp_path, env=env, prefix=[sys.executable, str(stub)])
    detail_handler = get_project_detail(
        lambda: ws, "p", None, lambda *a, **k: None, launch, threading.Lock(), lambda: False, env, cache
    )
    try:
        # Case A: asr_ready=True, espeak_ready=False -> aligner_ready is True, local_http_aligner_ready is False.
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
                            "asr_ready": True,
                            "custom_model": None,
                            "custom_error": None,
                        }
                    ],
                    "settings": [],
                }
            ),
            encoding="utf-8",
        )
        cache.start_check(["scenevoice-local"])
        assert _wait_until(lambda: cache.tool_state("scenevoice-local") == "ready", timeout=5.0)
        assert aligner_ready(env, cache) is True
        assert aligner_checking(cache) is False
        body_a = json.loads(detail_handler(Request("GET", "/api/projects/p")).body)
        assert body_a["aligner_ready"] is True
        assert body_a["aligner_checking"] is False
        assert body_a["local_http_aligner_ready"] is False
        assert body_a["local_http_aligner_checking"] is False

        # Case B: espeak_ready=True + TTS pack ready, asr_ready=False -> tool available=True, but aligner_ready MUST be False.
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
                            "models": [
                                {
                                    "id": "kokoro-en",
                                    "pack": "kokoro",
                                    "model_type": "kokoro",
                                    "speakers": ["af_heart"],
                                    "default_speaker": "af_heart",
                                }
                            ],
                            "espeak_ready": True,
                            "asr_ready": False,
                            "custom_model": None,
                            "custom_error": None,
                        }
                    ],
                    "settings": [],
                }
            ),
            encoding="utf-8",
        )
        cache.start_check(["scenevoice-local"])
        assert _wait_until(lambda: not aligner_ready(env, cache), timeout=5.0)
        body_b = json.loads(detail_handler(Request("GET", "/api/projects/p")).body)
        assert body_b["aligner_ready"] is False
        assert body_b["local_http_aligner_ready"] is False
    finally:
        cache.shutdown()

    # Case C: tools_cache is None -> aligner_ready uses cheap PATH lookup for scenevoice-local (not local-http-asr).
    user_bin = tmp_path / "bin"
    fake_tool(user_bin, "scenevoice-local", "pass")
    starter_env = tool_env({"PATH": str(user_bin), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    http_asr_env = {"PATH": str(tmp_path / "empty"), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"), "SCENEVOICE_LOCAL_HTTP_ASR_URL": "http://127.0.0.1:8001"}
    assert aligner_ready(starter_env, None) is True
    assert aligner_ready(http_asr_env, None) is False


def test_p1_tools_routes_put_delete_local_tts_model_rechecks_starter(tmp_path, monkeypatch):
    # P1: PUT/DELETE /api/tools/SCENEVOICE_LOCAL_TTS_MODEL saves/removes the setting and re-checks scenevoice-local.
    model_dir = tmp_path / "my-model"
    model_dir.mkdir()
    tools_file = tmp_path / "cfg" / "tools.env"
    env = {"PATH": str(tmp_path / "empty"), "SCENEVOICE_TOOLS_FILE": str(tools_file)}
    cache = ToolsCache(cwd=tmp_path, env=env)
    started_checks: list[tuple[str, ...]] = []
    monkeypatch.setattr(cache, "start_check", lambda names=None: started_checks.append(tuple(names or ())))
    monkeypatch.setattr(cache, "refresh_settings", lambda: None)

    routes = register_tools_routes(cwd=tmp_path, environ=env, cache=cache)
    assert routes["/api/tools/SCENEVOICE_LOCAL_TTS_MODEL"]["PUT"](
        Request("PUT", "/api/tools/SCENEVOICE_LOCAL_TTS_MODEL", json_body={"value": str(model_dir)})
    ).status == 200
    assert routes["/api/tools/SCENEVOICE_LOCAL_TTS_MODEL"]["DELETE"](
        Request("DELETE", "/api/tools/SCENEVOICE_LOCAL_TTS_MODEL")
    ).status == 200
    assert started_checks == [("scenevoice-local",), ("scenevoice-local",)]


def _wav_2s() -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x00\x01" * 48000)
    return buf.getvalue()


def test_p1_tools_cache_parses_cloning_model_fields_and_validates_types():
    # P1: _parse_starter_model accepts default_speaker=None only when supports_cloning=True,
    # defaults omitted supports_cloning=False / requires_espeak=True, and rejects non-bool values.
    pocket = _parse_starter_model(
        {
            "id": "pocket-en",
            "pack": "pocket",
            "model_type": "pocket",
            "speakers": [],
            "default_speaker": None,
            "supports_cloning": True,
            "requires_espeak": False,
        }
    )
    assert pocket is not None
    assert pocket.to_dict() == {
        "id": "pocket-en",
        "pack": "pocket",
        "model_type": "pocket",
        "speakers": [],
        "default_speaker": None,
        "supports_cloning": True,
        "requires_espeak": False,
    }
    # default_speaker=None rejected when supports_cloning is False (or omitted).
    assert (
        _parse_starter_model(
            {
                "id": "kokoro-en",
                "pack": "kokoro",
                "model_type": "kokoro",
                "speakers": ["af_heart"],
                "default_speaker": None,
            }
        )
        is None
    )
    # Non-bool supports_cloning / requires_espeak rejected.
    assert (
        _parse_starter_model(
            {
                "id": "pocket-en",
                "pack": "pocket",
                "model_type": "pocket",
                "speakers": [],
                "default_speaker": None,
                "supports_cloning": 1,
                "requires_espeak": False,
            }
        )
        is None
    )
    assert (
        _parse_starter_model(
            {
                "id": "kokoro-en",
                "pack": "kokoro",
                "model_type": "kokoro",
                "speakers": ["af_heart"],
                "default_speaker": "af_heart",
                "requires_espeak": "yes",
            }
        )
        is None
    )


def test_p1_catalog_local_pocket_and_cloning_custom_bypass_espeak_and_list_custom_voices(tmp_path):
    # P1: GET /api/catalog gates installed on (not requires_espeak or espeak_ready) for pack and custom models,
    # lists custom:<slug> voices from Voice Library for cloning models, and omits default_voices_by_model when default_speaker is None.
    from scenevoice.voices import add_voice

    voices_root = tmp_path / "voices"
    src_wav = tmp_path / "alice.wav"
    src_wav.write_bytes(_wav_2s())
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        "SCENEVOICE_VOICES_DIR": str(voices_root),
    }
    add_voice("alice", src_wav, transcript="Hello.", env=env)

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
                        "models": [
                            {
                                "id": "kokoro-en",
                                "pack": "kokoro",
                                "model_type": "kokoro",
                                "speakers": ["af_heart"],
                                "default_speaker": "af_heart",
                                "supports_cloning": False,
                                "requires_espeak": True,
                            },
                            {
                                "id": "pocket-en",
                                "pack": "pocket",
                                "model_type": "pocket",
                                "speakers": [],
                                "default_speaker": None,
                                "supports_cloning": True,
                                "requires_espeak": False,
                            },
                        ],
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

    cache = ToolsCache(cwd=tmp_path, env=env, prefix=[sys.executable, str(stub)])
    try:
        cache.start_check(["scenevoice-local"])
        assert _wait_until(lambda: cache.tool_state("scenevoice-local") == "ready", timeout=5.0)
        resp = get_catalog(env, tools_cache=cache)["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
        assert resp.status == 200
        local = json.loads(resp.body)["providers"]["local"]
        assert local["installed"] == {
            "local-kokoro": False,
            "local-kitten": False,
            "local-piper": False,
            "local-pocket": True,
            "local-custom": True,
        }
        assert local["voices_by_model"]["local-pocket"] == ["custom:alice"]
        assert local["voices_by_model"]["local-custom"] == ["custom:alice"]
        assert "local-pocket" not in local["default_voices_by_model"]
        assert "local-custom" not in local["default_voices_by_model"]
    finally:
        cache.shutdown()


def test_p1_catalog_degrades_cleanly_when_voice_library_is_corrupt(tmp_path):
    # P1: GET /api/catalog catches VoiceLibraryError from list_voices and returns HTTP 200 with [] instead of 500.
    bad_voices = tmp_path / "not_a_dir"
    bad_voices.write_text("corrupt", encoding="utf-8")
    env = {
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        "SCENEVOICE_VOICES_DIR": str(bad_voices),
    }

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
                        "models": [
                            {
                                "id": "pocket-en",
                                "pack": "pocket",
                                "model_type": "pocket",
                                "speakers": [],
                                "default_speaker": None,
                                "supports_cloning": True,
                                "requires_espeak": False,
                            }
                        ],
                        "espeak_ready": False,
                        "asr_ready": False,
                        "custom_model": None,
                        "custom_error": None,
                    }
                ],
                "settings": [],
            }
        ),
        encoding="utf-8",
    )

    cache = ToolsCache(cwd=tmp_path, env=env, prefix=[sys.executable, str(stub)])
    try:
        cache.start_check(["scenevoice-local"])
        assert _wait_until(lambda: cache.tool_state("scenevoice-local") == "ready", timeout=5.0)
        resp = get_catalog(env, tools_cache=cache)["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
        assert resp.status == 200
        local = json.loads(resp.body)["providers"]["local"]
        assert local["installed"]["local-pocket"] is True
        assert local["voices_by_model"]["local-pocket"] == []
    finally:
        cache.shutdown()
