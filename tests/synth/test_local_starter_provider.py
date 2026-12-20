"""P0/P1 & security tests for `LOCAL_STARTER` provider, `CHAR_LIMITS`, voices, `local-custom` drift, and env isolation."""

from __future__ import annotations

import hashlib
import io
import json
import os
import struct
import sys
import time
import wave
from pathlib import Path

from run_synth_helper import AUDIO, Recorder, plan_json, run
from tools_helper import tool_env as win_tool_env

from scenevoice.keys import KEY_NAMES
from scenevoice.synth import (
    MODELS,
    ProviderAudio,
    ProviderRequest,
    parse_record,
    run_synth,
    serialize_record,
)
from scenevoice.synth.limits import CHAR_LIMITS
from scenevoice.synth.make_local_starter_provider import (
    list_local_starter_voices,
    local_starter_not_ready,
    make_local_starter_provider,
)
from scenevoice.synth.provider_registry import (
    ELEVENLABS,
    LOCAL_HTTP,
    OPENROUTER,
    PROVIDERS,
    provider_for_model,
)
from scenevoice.tools.local_starter import LOCAL_STARTER_TOOL
from scenevoice.tools.settings import LOCAL_TTS_MODEL
from scenevoice.web.common_settings import common_settings
from scenevoice.web.read_record import read_record
from scenevoice.web.tools_cache import PROVIDER_TOOLS


def _pcm16_wav(sample_rate: int = 24000, frames: int = 400) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", 10000) * frames)
    return buf.getvalue()


def _write_fake_starter(bin_dir: Path, body: str) -> Path:
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "_fake_starter_impl.py"
    script.write_text(body, encoding="utf-8")
    if os.name == "nt":
        exe = bin_dir / f"{LOCAL_STARTER_TOOL}.cmd"
        exe.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = bin_dir / LOCAL_STARTER_TOOL
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    return exe


def _starter_env(user_bin: Path, tmp_path: Path, **extra: str) -> dict[str, str]:
    return win_tool_env({"PATH": str(user_bin), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"), **extra})


def _pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        kernel32.GetExitCodeProcess.restype = ctypes.c_int
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_int
        handle = kernel32.OpenProcess(0x1000, 0, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_uint32(0)
            return bool(kernel32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))) and code.value == 259
        finally:
            kernel32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _wait_pid_gone(pid: int, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            return True
        time.sleep(0.02)
    return not _pid_alive(pid)


def _status_payload(
    *,
    espeak_ready: bool = True,
    asr_ready: bool = True,
    packs: tuple[str, ...] = ("kokoro",),
    custom_path: str | None = None,
    custom_speakers: tuple[str, ...] = ("default",),
    custom_error: str | None = None,
) -> dict[str, object]:
    models = []
    for pack in packs:
        speakers = ["af_heart", "am_adam"] if pack == "kokoro" else ["default"]
        models.append(
            {
                "id": f"{pack}-v1",
                "pack": pack,
                "path": f"/data/tts/{pack}",
                "model_type": pack,
                "language": "en",
                "sample_rate": 24000,
                "speakers": speakers,
                "default_speaker": speakers[0],
                "supports_instructions": False,
                "default": pack == packs[0],
            }
        )
    payload: dict[str, object] = {
        "ok": custom_error is None,
        "data_dir": "/data",
        "espeak_data_dir": "/data/espeak-ng-data",
        "espeak_ready": espeak_ready,
        "default_tts": models[0]["id"] if models else None,
        "tts_models": models,
        "asr": {"id": "base.en", "ready": asr_ready, "path": "/data/asr"},
    }
    if custom_path is not None:
        payload["selected_tts"] = {
            "id": Path(custom_path).name or "custom",
            "pack": None,
            "path": custom_path,
            "model_type": "vits",
            "language": "en",
            "sample_rate": 22050,
            "speakers": list(custom_speakers),
            "default_speaker": custom_speakers[0],
            "supports_instructions": False,
            "default": False,
        }
    if custom_error is not None:
        payload["error"] = custom_error
    return payload


def test_p0_local_starter_spec_and_char_limits_registered() -> None:
    # P0: LOCAL_STARTER is registered with 5 models (including local-pocket), CHAR_LIMITS=2500 each, and PROVIDER_TOOLS["local"].
    expected_models = ("local-kokoro", "local-kitten", "local-piper", "local-pocket", "local-custom")
    spec = provider_for_model("local-kokoro")
    assert spec is not None
    from scenevoice.synth import DEEPGRAM

    assert PROVIDERS == (OPENROUTER, DEEPGRAM, ELEVENLABS, spec, LOCAL_HTTP)
    assert spec.id == "local"
    assert spec.display_name == "Local starter"
    assert spec.models == expected_models
    assert spec.env_names == ()
    assert spec.secret_env_name == ""
    assert spec.accepts_instruction is False
    assert spec.local_alignment is True
    assert spec.voice_error != ""
    assert spec.unsupported_label == "a Local starter model"
    assert spec.check_ready is local_starter_not_ready
    assert spec.factory is make_local_starter_provider
    assert PROVIDER_TOOLS.get("local") == LOCAL_STARTER_TOOL
    for m in expected_models:
        assert m in MODELS
        assert CHAR_LIMITS.get(m) == 2500


def test_p0_local_starter_voices_for_model_none_makes_zero_subprocess_calls(tmp_path: Path) -> None:
    # P0: voices_for(environ, model=None) returns () with zero subprocess calls; model-scoped returns speakers.
    user_bin = tmp_path / "bin"
    invoked = tmp_path / "invoked.txt"
    payload = _status_payload(packs=("kokoro",), custom_path="/custom/pack-a", custom_speakers=("alice", "bob"))
    _write_fake_starter(
        user_bin,
        "import json, pathlib\n"
        f"pathlib.Path({str(invoked)!r}).write_text('called')\n"
        f"print(json.dumps({payload!r}))\n",
    )
    env = _starter_env(user_bin, tmp_path, **{LOCAL_TTS_MODEL: "/custom/pack-a"})

    assert list_local_starter_voices(env, model=None) == ()
    assert not invoked.exists()

    # Positive control: with explicit model, discovers speakers from probe_local_starter.
    assert list_local_starter_voices(env, model="local-kokoro") == ("af_heart", "am_adam")
    assert invoked.exists()
    assert list_local_starter_voices(env, model="local-custom") == ("alice", "bob")


def test_p0_local_starter_readiness_checks_espeak_and_requested_pack(tmp_path: Path) -> None:
    # P0: local_starter_not_ready checks installed + espeak_ready + requested pack (or selected_tts for local-custom).
    user_bin = tmp_path / "bin"
    payload = _status_payload(espeak_ready=True, packs=("kokoro",), custom_path=str(tmp_path / "pack-a"))
    _write_fake_starter(user_bin, f"import json; print(json.dumps({payload!r}))\n")
    env = _starter_env(user_bin, tmp_path, **{LOCAL_TTS_MODEL: str(tmp_path / "pack-a")})

    assert local_starter_not_ready(env, "local-kokoro") is None
    assert local_starter_not_ready(env, "local-custom") is None
    missing_pack = local_starter_not_ready(env, "local-piper")
    assert missing_pack is not None and "piper" in missing_pack
    # P1: recovery hint emits valid `scenevoice-local setup --voice-pack <pack>` (never `--pack`).
    assert "scenevoice-local setup --voice-pack piper" in missing_pack
    assert "--pack " not in missing_pack

    # espeak_ready=False fails TTS readiness even when pack is installed.
    no_espeak = _status_payload(espeak_ready=False, packs=("kokoro",))
    _write_fake_starter(user_bin, f"import json; print(json.dumps({no_espeak!r}))\n")
    err = local_starter_not_ready(env, "local-kokoro")
    assert err is not None and "espeak" in err.lower()


def test_p0_make_local_starter_provider_sends_tts_1_no_instruction_and_tears_down(tmp_path: Path) -> None:
    # P0: on-demand starter provider launches one LocalStarterServer, sends HTTP model="tts-1" and no instructions,
    # reuses server across scenes, and terminates child on close().
    user_bin = tmp_path / "bin"
    requests_log = tmp_path / "requests.jsonl"
    pid_file = tmp_path / "server.pid"
    wav_bytes = _pcm16_wav()
    _write_fake_starter(
        user_bin,
        "import http.server, json, os, pathlib, signal, sys\n"
        f"LOG = pathlib.Path({str(requests_log)!r})\n"
        f"PID = pathlib.Path({str(pid_file)!r})\n"
        f"WAV = {wav_bytes!r}\n"
        "PID.write_text(str(os.getpid()))\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_POST(self):\n"
        "        length = int(self.headers.get('Content-Length', '0'))\n"
        "        body = json.loads(self.rfile.read(length).decode('utf-8'))\n"
        "        with LOG.open('a', encoding='utf-8') as f:\n"
        "            f.write(json.dumps({'path': self.path, 'body': body, 'argv': sys.argv[1:]}) + '\\n')\n"
        "        if body.get('model') != 'tts-1':\n"
        "            self.send_response(400)\n"
        "            self.end_headers()\n"
        "            self.wfile.write(b'bad model')\n"
        "            return\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Type', 'audio/wav')\n"
        "        self.send_header('Content-Length', str(len(WAV)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(WAV)\n"
        "srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)\n"
        "signal.signal(signal.SIGTERM, lambda *_: os._exit(0))\n"
        "sys.stdout.write(f'READY http://127.0.0.1:{srv.server_address[1]}\\n')\n"
        "sys.stdout.flush()\n"
        "srv.serve_forever()\n",
    )
    env = _starter_env(user_bin, tmp_path)
    provider = make_local_starter_provider(env, "local-kokoro")
    try:
        a1 = provider(ProviderRequest("First scene.", None, None, "af_heart", "ignored-style"))
        a2 = provider(ProviderRequest("Second scene.", None, None, "af_heart", None))
        assert a1 == ProviderAudio("audio/wav", wav_bytes)
        assert a2 == ProviderAudio("audio/wav", wav_bytes)
        pid = int(pid_file.read_text())
        assert _pid_alive(pid)
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()

    assert callable(getattr(provider, "close", None))

    assert _wait_pid_gone(pid, timeout=3.0)
    logged = [json.loads(line) for line in requests_log.read_text().splitlines()]
    assert len(logged) == 2
    assert logged[0]["argv"] == ["serve", "--mode", "tts", "--port", "0", "--tts-model=kokoro"]
    assert logged[0]["body"]["model"] == "tts-1"
    assert "instructions" not in logged[0]["body"]


def test_security_key_leak_run_synth_forwards_starter_data_dirs_and_withholds_keys(tmp_path: Path) -> None:
    # security (key leak): _keyless_factory_env forwards XDG_DATA_HOME, SCENEVOICE_LOCAL_DATA_DIR,
    # and SCENEVOICE_LOCAL_TTS_MODEL while withholding all hosted API keys.
    user_bin = tmp_path / "bin"
    payload = _status_payload(packs=("kokoro",))
    _write_fake_starter(user_bin, f"import json; print(json.dumps({payload!r}))\n")
    sentinel = "sk-SENTINEL-KEY-NEVER-LEAK"
    env = _starter_env(
        user_bin,
        tmp_path,
        XDG_DATA_HOME=str(tmp_path / "xdg-data"),
        SCENEVOICE_LOCAL_DATA_DIR=str(tmp_path / "local-data"),
        **{LOCAL_TTS_MODEL: str(tmp_path / "custom-dir")},
        OPENROUTER_API_KEY=sentinel,
        ELEVENLABS_API_KEY=sentinel,
        VERTEX_AUTHORIZATION_KEY=sentinel,
    )
    rec = Recorder()
    code, err = run(tmp_path, rec, env=env, model="local-kokoro", voice="af_heart", instruction=None)
    assert code == 0, err
    assert len(rec.envs) == 1
    passed = rec.envs[0]
    assert passed.get("XDG_DATA_HOME") == str(tmp_path / "xdg-data")
    assert passed.get("SCENEVOICE_LOCAL_DATA_DIR") == str(tmp_path / "local-data")
    assert passed.get(LOCAL_TTS_MODEL) == str(tmp_path / "custom-dir")
    assert not (set(KEY_NAMES) & set(passed))
    assert sentinel not in passed.values()


def test_p0_local_custom_drift_detection_refuses_switched_pack_without_spawning(tmp_path: Path) -> None:
    # P0: switching SCENEVOICE_LOCAL_TTS_MODEL from pack A to pack B (same speaker "default") refuses
    # `synth --scene 1 --model local-custom --voice default` via settings_mismatch before factory/WAV touch.
    pack_a = tmp_path / "pack-a"
    pack_b = tmp_path / "pack-b"
    pack_a.mkdir()
    pack_b.mkdir()
    user_bin = tmp_path / "bin"
    _write_fake_starter(
        user_bin,
        "import json, pathlib, sys\n"
        "args = sys.argv[1:]\n"
        "custom = next((a.split('=', 1)[1] for a in args if a.startswith('--tts-model=')), None)\n"
        "payload = {\n"
        "  'ok': True, 'data_dir': '/d', 'espeak_data_dir': '/d/e', 'espeak_ready': True,\n"
        "  'default_tts': None, 'tts_models': [], 'asr': {'id': 'base.en', 'ready': True, 'path': '/d/a'},\n"
        "}\n"
        "if custom:\n"
        "  payload['selected_tts'] = {\n"
        "    'id': pathlib.Path(custom).name, 'pack': None, 'path': custom, 'model_type': 'vits',\n"
        "    'language': 'en', 'sample_rate': 22050, 'speakers': ['default'], 'default_speaker': 'default',\n"
        "    'supports_instructions': False, 'default': False,\n"
        "  }\n"
        "print(json.dumps(payload))\n",
    )

    plan = tmp_path / "plan.json"
    plan.write_text(plan_json(1), encoding="utf-8")
    out = tmp_path / "out"

    env_a = _starter_env(user_bin, tmp_path, **{LOCAL_TTS_MODEL: str(pack_a)})
    rec_a = Recorder()
    err_a = io.StringIO()
    code_a = run_synth(
        plan, None, env_a, tmp_path / ".env", out,
        "default", "local-custom", None, rec_a.factory, err_a,
    )
    assert code_a == 0, err_a.getvalue()
    wav_before = (out / "audio" / "001.wav").read_bytes()
    recorded = json.loads((out / "synth_record.json").read_text(encoding="utf-8"))
    assert recorded["scenes"][0]["custom_model"] == str(pack_a.resolve())

    # Switch to pack B (same speaker "default"): must refuse via settings_mismatch without invoking factory.
    env_b = _starter_env(user_bin, tmp_path, **{LOCAL_TTS_MODEL: str(pack_b)})
    rec_b = Recorder()
    err_b = io.StringIO()
    code_b = run_synth(
        plan, None, env_b, tmp_path / ".env", out,
        "default", "local-custom", None, rec_b.factory, err_b, scene=1,
    )
    assert code_b == 1
    assert "custom_model" in err_b.getvalue()
    assert rec_b.models == []
    assert (out / "audio" / "001.wav").read_bytes() == wav_before


def test_p0_local_custom_record_parse_serialize_read_record_and_common_settings(tmp_path: Path) -> None:
    # P0: custom_model is required on local-custom, forbidden on non-custom models, omitted on non-custom
    # serialization, and included in web common_settings uniqueness check while returning 4 keys.
    sha = hashlib.sha256(AUDIO.wav).hexdigest()
    valid_custom_doc = {
        "scenes": [
            {
                "ordinal": 1,
                "sha256": sha,
                "voice": "default",
                "model": "local-custom",
                "instruction": None,
                "alignment": None,
                "custom_model": "/packs/a",
            }
        ]
    }
    raw_custom = (json.dumps(valid_custom_doc, indent=2) + "\n").encode("utf-8")
    parsed = parse_record(raw_custom)
    assert isinstance(parsed, tuple) and len(parsed) == 1
    assert getattr(parsed[0], "custom_model", None) == "/packs/a"
    assert json.loads(serialize_record(parsed).decode("utf-8")) == valid_custom_doc

    # Missing custom_model on local-custom is rejected by parse_record and web.read_record.
    missing_custom = json.loads(raw_custom)
    del missing_custom["scenes"][0]["custom_model"]
    assert not isinstance(parse_record(json.dumps(missing_custom).encode("utf-8")), tuple)

    # Extra custom_model on non-custom model (local-kokoro) is rejected by parse_record and web.read_record.
    extra_on_kokoro = {
        "scenes": [
            {
                "ordinal": 1,
                "sha256": sha,
                "voice": "af_heart",
                "model": "local-kokoro",
                "instruction": None,
                "alignment": None,
                "custom_model": "/packs/a",
            }
        ]
    }
    assert not isinstance(parse_record(json.dumps(extra_on_kokoro).encode("utf-8")), tuple)

    # Non-custom serialization omits custom_model (keeps 7 fields).
    valid_kokoro = json.loads(json.dumps(extra_on_kokoro))
    del valid_kokoro["scenes"][0]["custom_model"]
    parsed_k = parse_record(json.dumps(valid_kokoro).encode("utf-8"))
    assert isinstance(parsed_k, tuple)
    assert "custom_model" not in json.loads(serialize_record(parsed_k).decode("utf-8"))["scenes"][0]

    # web.read_record + common_settings: matching returns 4-key dict; differing custom_model returns None.
    d1 = tmp_path / "d1"
    d1.mkdir()
    (d1 / "synth_record.json").write_bytes(raw_custom)
    r1 = read_record(d1, None)
    assert r1.state == "ok" and len(r1.items) == 1
    assert getattr(r1.items[0], "custom_model", None) == "/packs/a"
    cs = common_settings(r1.items)
    assert cs == {"voice": "default", "model": "local-custom", "instruction": None}

    d2 = tmp_path / "d2"
    d2.mkdir()
    two_packs = {
        "scenes": [
            valid_custom_doc["scenes"][0],
            {**valid_custom_doc["scenes"][0], "ordinal": 2, "custom_model": "/packs/b"},
        ]
    }
    (d2 / "synth_record.json").write_text(json.dumps(two_packs), encoding="utf-8")
    r2 = read_record(d2, None)
    assert r2.state == "ok" and len(r2.items) == 2
    assert common_settings(r2.items) is None


def _make_voice_library(tmp_path: Path, slug: str = "alice", *, transcript: str | None = "Hello ref.") -> tuple[Path, bytes]:
    """Create a normalized Voice Library entry under `tmp_path / 'voices'` and return (voices_dir, reference_wav_bytes)."""
    from scenevoice.voices import add_voice, voice_wav_path

    voices_root = tmp_path / "voices"
    src_wav = tmp_path / f"{slug}_src.wav"
    # 2 seconds of valid 24 kHz mono PCM16 WAV (meets Voice Library >= 1.5s duration rule).
    src_wav.write_bytes(_pcm16_wav(sample_rate=24000, frames=48000))
    env = {"SCENEVOICE_VOICES_DIR": str(voices_root)}
    add_voice(slug, src_wav, transcript=transcript, env=env)
    wav_bytes = voice_wav_path(slug, env=env).read_bytes()
    return voices_root, wav_bytes


def _pocket_status_payload(
    *,
    espeak_ready: bool = False,
    include_pocket: bool = True,
    include_kokoro: bool = False,
    custom_path: str | None = None,
    custom_cloning: bool = False,
    custom_requires_espeak: bool = True,
) -> dict[str, object]:
    models: list[dict[str, object]] = []
    if include_pocket:
        models.append(
            {
                "id": "pocket-tts-int8",
                "pack": "pocket",
                "path": "/data/tts/pocket",
                "model_type": "pocket",
                "speakers": [],
                "default_speaker": None,
                "supports_cloning": True,
                "requires_espeak": False,
            }
        )
    if include_kokoro:
        models.append(
            {
                "id": "kokoro-v1",
                "pack": "kokoro",
                "path": "/data/tts/kokoro",
                "model_type": "kokoro",
                "speakers": ["af_heart"],
                "default_speaker": "af_heart",
                "supports_cloning": False,
                "requires_espeak": True,
            }
        )
    payload: dict[str, object] = {
        "ok": True,
        "data_dir": "/data",
        "espeak_data_dir": "/data/espeak-ng-data",
        "espeak_ready": espeak_ready,
        "default_tts": models[0]["id"] if models else None,
        "tts_models": models,
        "asr": {"id": "base.en", "ready": False, "path": "/data/asr"},
    }
    if custom_path is not None:
        payload["selected_tts"] = {
            "id": Path(custom_path).name or "custom",
            "pack": None,
            "path": custom_path,
            "model_type": "pocket" if custom_cloning else "vits",
            "speakers": [] if custom_cloning else ["default"],
            "default_speaker": None if custom_cloning else "default",
            "supports_cloning": custom_cloning,
            "requires_espeak": custom_requires_espeak,
        }
    return payload


def test_p0_local_starter_not_ready_espeak_gate4_checks_target_model_requires_espeak(tmp_path: Path) -> None:
    # P0 (espeak gate 4): local_starter_not_ready resolves target model FIRST and checks espeak_ready
    # ONLY when target.requires_espeak is True.
    user_bin = tmp_path / "bin"
    custom_dir = tmp_path / "pocket-fp32"
    custom_dir.mkdir()
    payload = _pocket_status_payload(
        espeak_ready=False,
        include_pocket=True,
        include_kokoro=True,
        custom_path=str(custom_dir),
        custom_cloning=True,
        custom_requires_espeak=False,
    )
    _write_fake_starter(user_bin, f"import json; print(json.dumps({payload!r}))\n")
    env = _starter_env(user_bin, tmp_path, **{LOCAL_TTS_MODEL: str(custom_dir)})

    assert local_starter_not_ready(env, "local-pocket") is None
    assert local_starter_not_ready(env, "local-custom") is None
    kokoro_err = local_starter_not_ready(env, "local-kokoro")
    assert kokoro_err is not None and "espeak" in kokoro_err.lower()


def test_p0_resolved_custom_voice_computes_live_sha256_ignoring_stale_voice_json(tmp_path: Path) -> None:
    # P0: resolve_custom_voice computes live SHA-256 of reference.wav bytes read, never trusting voice.json sha256.
    from scenevoice.synth.resolved_custom_voice import (
        ResolvedCustomVoice,
        resolve_custom_voice,
    )

    voices_root, wav_bytes = _make_voice_library(tmp_path, "alice", transcript="Original transcript.")
    # Tamper voice.json with a stale sha256 while leaving reference.wav intact.
    meta_path = voices_root / "alice" / "voice.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    stale_sha = "0" * 64
    meta["sha256"] = stale_sha
    meta_path.write_text(json.dumps(meta), encoding="utf-8")

    env = {"SCENEVOICE_VOICES_DIR": str(voices_root)}
    resolved = resolve_custom_voice("custom:alice", env)
    live_sha = hashlib.sha256(wav_bytes).hexdigest()
    assert isinstance(resolved, ResolvedCustomVoice)
    assert resolved.slug == "alice"
    assert resolved.wav_bytes == wav_bytes
    assert resolved.sha256 == live_sha
    assert resolved.sha256 != stale_sha
    assert resolved.transcript == "Original transcript."


def test_p0_check_synth_args_custom_voice_rules_offline(tmp_path: Path, monkeypatch) -> None:
    # P0: check_synth_args is 100% offline (zero subprocess calls): requires custom:<slug> for local-pocket,
    # rejects custom:<slug> for all statically non-cloning models (including voices=None providers),
    # and accepts both custom:<slug> and preset strings for local-custom.
    import argparse

    from scenevoice.cli.check_synth_args import check_synth_args
    from scenevoice.tools import local_starter as ls_mod

    def _forbid_probe(*_a, **_k):
        raise AssertionError("check_synth_args must be 100% offline (zero subprocess calls)")

    monkeypatch.setattr(ls_mod, "probe_local_starter", _forbid_probe)

    def _run_check(model: str, voice: str) -> str | None:
        parser = argparse.ArgumentParser(prog="scenevoice synth")
        errors: list[str] = []

        def _err(msg: str) -> None:
            errors.append(msg)
            raise SystemExit(2)

        parser.error = _err  # type: ignore[method-assign]
        ns = argparse.Namespace(model=model, voice=voice, instruction=None, synth_parser=parser)
        try:
            check_synth_args(ns)
        except SystemExit:
            return errors[0] if errors else "exit"
        return None

    # Statically cloning (local-pocket, fish-audio/s3-pro): requires custom:<slug>, rejects presets.
    for cloning_only_model in ("local-pocket", "fish-audio/s3-pro"):
        assert _run_check(cloning_only_model, "custom:alice") is None
        assert _run_check(cloning_only_model, "af_heart") is not None
        assert _run_check(cloning_only_model, "custom:BAD SLUG") is not None

    # Statically non-cloning (including voices=None providers): rejects custom:<slug>.
    for non_cloning_model in (
        "local-kokoro",
        "local-kitten",
        "local-piper",
        "deepgram-aura-2",
        "google/gemini-3.8-flash-tts",
    ):
        err = _run_check(non_cloning_model, "custom:alice")
        assert err is not None, f"expected {non_cloning_model} to reject custom:alice"

    # Dynamic (local-custom) and dual-mode (local-http, custom OpenRouter author/slug, ElevenLabs): accept both custom:<slug> and preset strings offline.
    for dual_model in ("local-custom", "local-http", "openai/tts-1", "eleven_flash_v2_5", "eleven_v4"):
        assert _run_check(dual_model, "custom:alice") is None
        assert _run_check(dual_model, "default") is None
        assert _run_check(dual_model, "custom:BAD SLUG") is not None
        assert _run_check(dual_model, "   ") is not None


def test_p0_run_synth_local_pocket_cloning_transport_provenance_and_fail_closed_regen(tmp_path: Path) -> None:
    # P0: full local-pocket cloning flow via run_synth + make_provider: resolves custom voice once,
    # forwards SCENEVOICE_VOICES_DIR, base64-encodes once per invocation, omits "voice"/"reference_text"
    # in POST /v1/audio/speech, writes live voice_ref_sha256 + voice_ref_text:null, and fails closed
    # on --scene 1 when reference.wav bytes drift on disk.
    import base64

    from scenevoice.synth.make_provider import make_provider

    voices_root, ref_wav = _make_voice_library(tmp_path, "alice", transcript="Should not be sent to Pocket.")
    ref_b64 = base64.b64encode(ref_wav).decode("ascii")
    live_sha = hashlib.sha256(ref_wav).hexdigest()

    user_bin = tmp_path / "bin"
    requests_log = tmp_path / "requests.jsonl"
    status_payload = _pocket_status_payload(espeak_ready=False, include_pocket=True)
    out_wav = _pcm16_wav()
    _write_fake_starter(
        user_bin,
        "import http.server, json, os, pathlib, signal, sys\n"
        f"STATUS = {status_payload!r}\n"
        f"LOG = pathlib.Path({str(requests_log)!r})\n"
        f"WAV = {out_wav!r}\n"
        "if sys.argv[1:2] == ['status']:\n"
        "    print(json.dumps(STATUS))\n"
        "    raise SystemExit(0)\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_POST(self):\n"
        "        length = int(self.headers.get('Content-Length', '0'))\n"
        "        body = json.loads(self.rfile.read(length).decode('utf-8'))\n"
        "        with LOG.open('a', encoding='utf-8') as f:\n"
        "            f.write(json.dumps({'argv': sys.argv[1:], 'body': body, 'voices_dir': os.environ.get('SCENEVOICE_VOICES_DIR')}) + '\\n')\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Type', 'audio/wav')\n"
        "        self.send_header('Content-Length', str(len(WAV)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(WAV)\n"
        "srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)\n"
        "signal.signal(signal.SIGTERM, lambda *_: os._exit(0))\n"
        "sys.stdout.write(f'READY http://127.0.0.1:{srv.server_address[1]}\\n')\n"
        "sys.stdout.flush()\n"
        "srv.serve_forever()\n",
    )

    plan = tmp_path / "plan.json"
    plan.write_text(plan_json(2), encoding="utf-8")
    out = tmp_path / "out"
    env = _starter_env(user_bin, tmp_path, SCENEVOICE_VOICES_DIR=str(voices_root))
    err = io.StringIO()
    code = run_synth(
        plan, None, env, tmp_path / ".env", out,
        "custom:alice", "local-pocket", None, make_provider, err,
    )
    assert code == 0, err.getvalue()

    logged = [json.loads(line) for line in requests_log.read_text(encoding="utf-8").splitlines()]
    assert len(logged) == 2
    assert logged[0]["argv"] == ["serve", "--mode", "tts", "--port", "0", "--tts-model=pocket"]
    assert logged[0]["voices_dir"] == str(voices_root)
    assert logged[0]["body"] == {
        "model": "tts-1",
        "input": "body 1",
        "response_format": "wav",
        "reference_audio": ref_b64,
    }
    assert "voice" not in logged[0]["body"]
    assert "reference_text" not in logged[0]["body"]

    recorded = json.loads((out / "synth_record.json").read_text(encoding="utf-8"))
    assert recorded["scenes"][0]["voice"] == "custom:alice"
    assert recorded["scenes"][0]["model"] == "local-pocket"
    assert recorded["scenes"][0]["voice_ref_sha256"] == live_sha
    assert recorded["scenes"][0]["voice_ref_text"] is None

    # Mutate reference.wav bytes on disk (leaving voice.json untouched) -> --scene 1 must fail closed!
    (voices_root / "alice" / "reference.wav").write_bytes(_pcm16_wav(sample_rate=24000, frames=48100))
    err_regen = io.StringIO()
    code_regen = run_synth(
        plan, None, env, tmp_path / ".env", out,
        "custom:alice", "local-pocket", None, make_provider, err_regen, scene=1,
    )
    assert code_regen == 1
    assert "voice_ref_sha256" in err_regen.getvalue()
    # Provider was NOT invoked for the refused regen.
    assert len(requests_log.read_text(encoding="utf-8").splitlines()) == 2


def test_p0_run_synth_local_custom_dynamic_cloning_vs_preset_enforcement(tmp_path: Path) -> None:
    # P0: local-custom dynamically enforces custom:<slug> when supports_cloning=True (bypassing empty speakers),
    # rejects presets when cloning, and rejects custom:<slug> when supports_cloning=False.
    voices_root, ref_wav = _make_voice_library(tmp_path, "alice")
    live_sha = hashlib.sha256(ref_wav).hexdigest()
    custom_dir = tmp_path / "pocket-fp32"
    custom_dir.mkdir()
    user_bin = tmp_path / "bin"

    # Case 1: supports_cloning=True -> accepts custom:alice, rejects preset "default".
    cloning_payload = _pocket_status_payload(
        espeak_ready=False,
        include_pocket=False,
        custom_path=str(custom_dir),
        custom_cloning=True,
        custom_requires_espeak=False,
    )
    _write_fake_starter(user_bin, f"import json; print(json.dumps({cloning_payload!r}))\n")
    env = _starter_env(
        user_bin,
        tmp_path,
        SCENEVOICE_VOICES_DIR=str(voices_root),
        **{LOCAL_TTS_MODEL: str(custom_dir)},
    )
    plan = tmp_path / "plan.json"
    plan.write_text(plan_json(1), encoding="utf-8")

    # Rejects preset string when cloning.
    err_preset = io.StringIO()
    code_preset = run_synth(
        plan, None, env, tmp_path / ".env", tmp_path / "out_preset",
        "default", "local-custom", None, lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not spawn")), err_preset,
    )
    assert code_preset == 1

    # Accepts custom:alice and records custom_model + voice_ref_sha256 + voice_ref_text:null.
    seen_custom_voices: list[object] = []

    def _cloning_factory(factory_env, model, *, directory=None, custom_voice=None):
        seen_custom_voices.append(custom_voice)
        return lambda req: AUDIO

    out_clone = tmp_path / "out_clone"
    err_clone = io.StringIO()
    code_clone = run_synth(
        plan, None, env, tmp_path / ".env", out_clone,
        "custom:alice", "local-custom", None, _cloning_factory, err_clone,
    )
    assert code_clone == 0, err_clone.getvalue()
    assert len(seen_custom_voices) == 1 and getattr(seen_custom_voices[0], "sha256", None) == live_sha
    rec = json.loads((out_clone / "synth_record.json").read_text(encoding="utf-8"))
    assert rec["scenes"][0]["custom_model"] == str(custom_dir.resolve())
    assert rec["scenes"][0]["voice_ref_sha256"] == live_sha
    assert rec["scenes"][0]["voice_ref_text"] is None

    # Case 2: supports_cloning=False -> rejects custom:alice.
    non_cloning_payload = _pocket_status_payload(
        espeak_ready=True,
        include_pocket=False,
        custom_path=str(custom_dir),
        custom_cloning=False,
        custom_requires_espeak=True,
    )
    _write_fake_starter(user_bin, f"import json; print(json.dumps({non_cloning_payload!r}))\n")
    err_non_clone = io.StringIO()
    code_non_clone = run_synth(
        plan, None, env, tmp_path / ".env", tmp_path / "out_non_clone",
        "custom:alice", "local-custom", None, lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not spawn")), err_non_clone,
    )
    assert code_non_clone == 1


def test_p0_run_speak_local_pocket_cloning_writes_single_wav_without_record(tmp_path: Path) -> None:
    # P0: run_speak with local-pocket + custom:<slug> shares resolve_custom_voice and cloning transport,
    # writing one WAV with no synth_record.json or audio/ directory (SPEC.md).
    from scenevoice.synth.run_speak import run_speak

    voices_root, ref_wav = _make_voice_library(tmp_path, "alice")
    live_sha = hashlib.sha256(ref_wav).hexdigest()
    user_bin = tmp_path / "bin"
    payload = _pocket_status_payload(espeak_ready=False, include_pocket=True)
    _write_fake_starter(user_bin, f"import json; print(json.dumps({payload!r}))\n")
    env = _starter_env(user_bin, tmp_path, SCENEVOICE_VOICES_DIR=str(voices_root))

    seen_custom_voices: list[object] = []

    def _factory(factory_env, model, *, directory=None, custom_voice=None):
        seen_custom_voices.append(custom_voice)
        return lambda req: AUDIO

    out_dir = tmp_path / "speak_out"
    out_dir.mkdir()
    out_wav = out_dir / "clip.wav"
    err = io.StringIO()
    code = run_speak(
        "Hello cloned speak.", None, env, tmp_path / ".env", out_wav,
        "custom:alice", "local-pocket", None, _factory, err,
    )
    assert code == 0, err.getvalue()
    assert out_wav.read_bytes() == AUDIO.wav
    assert len(seen_custom_voices) == 1 and getattr(seen_custom_voices[0], "sha256", None) == live_sha
    assert not (out_dir / "synth_record.json").exists()
    assert not (out_dir / "audio").exists()

    # Negative: non-cloning model rejects custom:alice in run_speak.
    err_bad = io.StringIO()
    code_bad = run_speak(
        "Hello.", None, env, tmp_path / ".env", out_dir / "bad.wav",
        "custom:alice", "deepgram-aura-2", None, _factory, err_bad,
    )
    assert code_bad == 1
    assert not (out_dir / "bad.wav").exists()
