"""HF_TTS provider spec, readiness, factory error isolation, closeable lifecycle, and fail-closed model_ref."""

from __future__ import annotations

import io
import json
import struct
import sys
import wave
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from run_synth_helper import Recorder, run
from scipy.io import wavfile
from tools_helper import fake_tool
from tools_helper import tool_env as win_env

from scenevoice.progress import Failure
from scenevoice.synth import (
    MODELS,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
    RecordEntry,
    parse_record,
    serialize_record,
)
from scenevoice.synth.check_body_chars import check_body_chars
from scenevoice.synth.hf_tts_ready import hf_tts_not_ready
from scenevoice.synth.limits import CHAR_LIMITS
from scenevoice.synth.make_hf_tts_provider import make_hf_tts_provider
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.provider_registry import PROVIDERS, provider_for_model
from scenevoice.synth.synth_scenes import synth_scenes
from scenevoice.tools.hf_tts import HF_TTS_COMMAND
from scenevoice.tools.local_http import LocalHttpError
from scenevoice.tools.settings import HF_TTS_MODEL, LOCAL_HTTP_MODEL
from scenevoice.validation import Violation
from scenevoice.web.tools_cache import PROVIDER_TOOLS

MODEL = "hf-tts"


def _pcm16_wav(sample_rate: int = 16000, frames: int = 1600, *, amplitude: int = 32000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(struct.pack("<h", amplitude) * frames)
    return buf.getvalue()


def _ready_env(tmp_path: Path, *, model_dir: Path | None = None, wrapper_body: str = "sys.exit(0)") -> dict[str, str]:
    user_bin = tmp_path / "user-bin"
    fake_tool(user_bin, HF_TTS_COMMAND, wrapper_body)
    if model_dir is None:
        model_dir = tmp_path / "hf-model"
        model_dir.mkdir(exist_ok=True)
    return win_env(
        {
            "PATH": str(user_bin),
            "HOME": str(tmp_path),
            "HF_HUB_CACHE": str(tmp_path / "hf" / "hub"),
            "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
            HF_TTS_MODEL: str(model_dir),
        }
    )


def _fake_wrapper_body(log_path: Path, *, amplitude: int = 32000) -> str:
    return (
        "import http.server, io, json, signal, struct, sys, wave\n"
        "def _wav():\n"
        "    buf = io.BytesIO()\n"
        "    with wave.open(buf, 'wb') as wf:\n"
        "        wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000)\n"
        f"        wf.writeframes(struct.pack('<h', {amplitude}) * 1600)\n"
        "    return buf.getvalue()\n"
        "WAV = _wav()\n"
        "class H(http.server.BaseHTTPRequestHandler):\n"
        "    def log_message(self, *a): pass\n"
        "    def do_POST(self):\n"
        "        n = int(self.headers.get('Content-Length', '0') or '0')\n"
        "        body = json.loads(self.rfile.read(n).decode('utf-8'))\n"
        f"        with open({str(log_path)!r}, 'a', encoding='utf-8') as f:\n"
        "            f.write(json.dumps(body) + '\\n')\n"
        "        self.send_response(200)\n"
        "        self.send_header('Content-Type', 'audio/wav')\n"
        "        self.send_header('Content-Length', str(len(WAV)))\n"
        "        self.end_headers()\n"
        "        self.wfile.write(WAV)\n"
        "srv = http.server.ThreadingHTTPServer(('127.0.0.1', 0), H)\n"
        "port = srv.server_address[1]\n"
        "def _stop(*a): raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM, _stop)\n"
        "print(f'READY http://127.0.0.1:{port}', flush=True)\n"
        "try:\n"
        "    srv.serve_forever(poll_interval=0.05)\n"
        "except (KeyboardInterrupt, SystemExit):\n"
        "    pass\n"
        "finally:\n"
        "    srv.server_close()\n"
    )


def test_p0_hf_tts_spec_registered_before_local_http_with_2500_char_cap():
    # P0: HF_TTS ProviderSpec is registered immediately before LOCAL_HTTP with local_alignment=True and 2500-char cap.
    assert MODEL in MODELS
    assert [spec.id for spec in PROVIDERS] == [
        "vertex",
        "elevenlabs",
        "piper",
        "hf_tts",
        "local_http",
    ]
    spec = provider_for_model(MODEL)
    assert spec is not None
    assert spec.id == "hf_tts"
    assert spec.display_name == "Hugging Face TTS"
    assert spec.models == (MODEL,)
    assert spec.local_alignment is True
    assert spec.accepts_language is False
    assert spec.accepts_instruction is True
    assert spec.voices is None
    assert spec.env_names == ()
    assert spec.secret_env_name == ""
    assert spec.check_body_limit is check_body_chars
    assert spec.factory is make_hf_tts_provider
    assert spec.check_ready is hf_tts_not_ready
    assert spec.unsupported_label == "a Hugging Face TTS model"
    assert spec.language_hint == "Hugging Face TTS voices use the configured model's language in this release"
    assert CHAR_LIMITS.get(MODEL) == 2500
    assert PROVIDER_TOOLS.get("hf_tts") == HF_TTS_COMMAND


def test_p1_hf_tts_not_ready_returns_none_when_present_and_message_when_missing(tmp_path):
    # P1: hf_tts_not_ready delegates to find_hf_tts offline.
    env = _ready_env(tmp_path)
    assert hf_tts_not_ready(env, MODEL) is None

    missing_model = {k: v for k, v in env.items() if k != HF_TTS_MODEL}
    msg = hf_tts_not_ready(missing_model, MODEL)
    assert isinstance(msg, str) and HF_TTS_MODEL in msg

    bad_model = {**env, HF_TTS_MODEL: str(tmp_path / "does-not-exist")}
    msg_bad = hf_tts_not_ready(bad_model, MODEL)
    assert isinstance(msg_bad, str) and "not found" in msg_bad


def test_p0_make_hf_tts_provider_fails_closed_without_reading_tools_file(tmp_path):
    # P0 (fail-closed): make_hf_tts_provider uses allow_tools_file=False and never spawns or reads tools.env.
    user_bin = tmp_path / "user-bin"
    spawned = tmp_path / "spawned"
    fake_tool(user_bin, HF_TTS_COMMAND, f"open({str(spawned)!r}, 'w').write('yes')")
    model_dir = tmp_path / "hf-model"
    model_dir.mkdir()
    tools_file = tmp_path / "tools.env"
    tools_file.write_text(f"{HF_TTS_MODEL}='{model_dir}'\n", encoding="utf-8")

    env_without_model = win_env(
        {
            "PATH": str(user_bin),
            "HOME": str(tmp_path),
            "SCENEVOICE_TOOLS_FILE": str(tools_file),
        }
    )
    with pytest.raises(ProviderError) as exc:
        make_hf_tts_provider(env_without_model, MODEL)
    assert exc.value.kind == "invalid_input"
    assert HF_TTS_MODEL in str(exc.value)
    assert not spawned.exists()


def test_p0_make_hf_tts_provider_synthesizes_normalizes_forwards_instruction_and_closes(tmp_path):
    # P0: make_hf_tts_provider launches HfTtsProcess, forwards instruction, normalizes to 24kHz mono -1 dBFS, and closes.
    log_path = tmp_path / "requests.jsonl"
    env = _ready_env(tmp_path, wrapper_body=_fake_wrapper_body(log_path))
    provider = make_hf_tts_provider(env, MODEL)
    try:
        audio = provider(ProviderRequest("Hello world.", None, None, "serena", None, "Speak warmly."))
        assert isinstance(audio, ProviderAudio)
        assert audio.mime_type == "audio/wav"
        rate, samples = wavfile.read(io.BytesIO(audio.wav))
        assert rate == 24000
        assert samples.ndim == 1 and samples.dtype == np.int16
        assert int(np.max(np.abs(samples))) <= 29205

        with pytest.raises(ProviderError) as blank_exc:
            provider(ProviderRequest("   ", None, None, "serena", None, None))
        assert blank_exc.value.kind == "invalid_input"
    finally:
        close = getattr(provider, "close", None)
        assert callable(close)
        close()

    rows = [json.loads(line) for line in log_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 1
    assert rows[0]["voice"] == "serena"
    assert rows[0]["input"] == "Hello world."
    assert rows[0]["instructions"] == "Speak warmly."

    # After close(), synthesizing fails with provider_down (process torn down).
    with pytest.raises(ProviderError) as closed_exc:
        provider(ProviderRequest("After close.", None, None, "serena", None, None))
    assert closed_exc.value.kind == "provider_down"


def test_p0_make_hf_tts_provider_maps_startup_failure_to_provider_down(tmp_path):
    # P0: child startup failure maps to ProviderError(kind="provider_down").
    env = _ready_env(tmp_path, wrapper_body="sys.stderr.write('model load failed\\n'); sys.exit(1)")
    with pytest.raises(ProviderError) as exc:
        make_hf_tts_provider(env, MODEL)
    assert exc.value.kind == "provider_down"
    assert "model load failed" in str(exc.value)


@pytest.mark.parametrize(
    ("err", "expected_status", "expected_kind"),
    [
        pytest.param(LocalHttpError("HTTP 401", status=401, kind="other"), 401, "other", id="http-401-other"),
        pytest.param(LocalHttpError("HTTP 429", status=429, kind="other"), 429, "other", id="http-429-other"),
        pytest.param(
            LocalHttpError("HTTP 400: Unknown voice 'nope'; available speakers: aiden, serena", status=400, kind="other"),
            400,
            "other",
            id="http-400-unknown-voice",
        ),
        pytest.param(LocalHttpError("HTTP 503", status=503, kind="provider_down"), 503, "provider_down", id="http-503-down"),
        pytest.param(LocalHttpError("connection refused", status=None, kind="provider_down"), None, "provider_down", id="conn-down"),
    ],
)
def test_p0_make_hf_tts_provider_preserves_error_kind_status_without_local_http_hint(
    tmp_path, monkeypatch, err, expected_status, expected_kind
):
    # P0: LocalHttpError preserves status and non-None kind without appending SCENEVOICE_LOCAL_HTTP_MODEL hint.
    class _StubProc:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            self.closed = False

        def synthesize(self, voice: str, text: str, *, instruction: str | None = None) -> bytes | LocalHttpError:
            return err

        def close(self) -> None:
            self.closed = True

    monkeypatch.setattr(sys.modules["scenevoice.synth.make_hf_tts_provider"], "HfTtsProcess", _StubProc, raising=False)
    provider = make_hf_tts_provider(_ready_env(tmp_path), MODEL)
    try:
        with pytest.raises(ProviderError) as exc:
            provider(ProviderRequest("Hello.", None, None, "serena", None, None))
        assert exc.value.status == expected_status
        assert exc.value.kind == expected_kind
        assert exc.value.kind is not None
        assert LOCAL_HTTP_MODEL not in str(exc.value)
        if expected_status == 400:
            assert "Unknown voice" in str(exc.value)
            assert "available speakers" in str(exc.value)
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()


def test_p0_synth_scenes_never_maps_hf_tts_401_or_429_to_bad_key_or_quota(tmp_path, monkeypatch):
    # P0: synth_scenes keeps kind="other" for hf-tts HTTP 401/429 (never bad_key/quota).
    class _StubProc:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            pass

        def synthesize(self, voice: str, text: str, *, instruction: str | None = None) -> bytes | LocalHttpError:
            return LocalHttpError("HTTP 429", status=429, kind="other")

        def close(self) -> None:
            pass

    monkeypatch.setattr(sys.modules["scenevoice.synth.make_hf_tts_provider"], "HfTtsProcess", _StubProc, raising=False)
    provider = make_hf_tts_provider(_ready_env(tmp_path), MODEL)
    out_dir = tmp_path / "out"
    (out_dir / "audio").mkdir(parents=True)
    scene = PlanScene(1, "Intro", "Hello.")
    failure = synth_scenes([scene], None, "serena", None, out_dir, provider, lambda _t: None, plan=[scene])
    assert isinstance(failure, Failure)
    assert failure.kind == "other"
    assert failure.status == 429


def test_p0_serialize_record_writes_model_ref_only_for_hf_tts():
    # P0: hf-tts writes "model_ref"; non-hf-tts omits "model_ref" (7-key output unchanged).
    hf_entry = RecordEntry(1, "a" * 64, "serena", MODEL, None, None, None, model_ref="org/voice")
    hf_doc = json.loads(serialize_record((hf_entry,)).decode("utf-8"))
    assert hf_doc["scenes"][0]["model_ref"] == "org/voice"

    other_entry = RecordEntry(1, "a" * 64, "alloy", "local-http", None, None, None)
    other_doc = json.loads(serialize_record((other_entry,)).decode("utf-8"))
    assert "model_ref" not in other_doc["scenes"][0]
    assert set(other_doc["scenes"][0]) == {
        "ordinal",
        "sha256",
        "voice",
        "model",
        "language",
        "instruction",
        "alignment",
    }


@pytest.mark.parametrize(
    ("item", "valid"),
    [
        pytest.param(
            {
                "ordinal": 1,
                "sha256": "a" * 64,
                "voice": "serena",
                "model": MODEL,
                "language": None,
                "instruction": "Warm.",
                "alignment": None,
                "model_ref": "org/voice",
            },
            True,
            id="hf-tts-valid-repo-id",
        ),
        pytest.param(
            {
                "ordinal": 1,
                "sha256": "a" * 64,
                "voice": "serena",
                "model": MODEL,
                "language": None,
                "instruction": None,
                "alignment": None,
            },
            False,
            id="hf-tts-missing-model-ref",
        ),
        pytest.param(
            {
                "ordinal": 1,
                "sha256": "a" * 64,
                "voice": "serena",
                "model": MODEL,
                "language": None,
                "instruction": None,
                "alignment": None,
                "model_ref": "\\\\server\\share\\model",
            },
            False,
            id="hf-tts-unc-model-ref",
        ),
        pytest.param(
            {
                "ordinal": 1,
                "sha256": "a" * 64,
                "voice": "serena",
                "model": MODEL,
                "language": None,
                "instruction": None,
                "alignment": None,
                "model_ref": "../escape",
            },
            False,
            id="hf-tts-traversal-model-ref",
        ),
        pytest.param(
            {
                "ordinal": 1,
                "sha256": "a" * 64,
                "voice": "alloy",
                "model": "local-http",
                "language": None,
                "instruction": None,
                "alignment": None,
                "model_ref": "org/voice",
            },
            False,
            id="non-hf-tts-forbids-model-ref",
        ),
    ],
)
def test_p0_parse_record_enforces_model_ref_contract(item, valid):
    # P0 + security (outside project): parse_record requires valid model_ref for hf-tts and forbids it elsewhere.
    result = parse_record(json.dumps({"scenes": [item]}).encode("utf-8"))
    if valid:
        assert isinstance(result, tuple) and len(result) == 1
        assert result[0].model_ref == item["model_ref"]
    else:
        assert isinstance(result, Violation)


def test_p0_hf_tts_scene_continuation_refuses_mismatched_model_ref_before_factory(tmp_path):
    # P0: --scene continuation (existing or unrecorded scene) refuses in preflight when SCENEVOICE_HF_TTS_MODEL differs.
    model_a = tmp_path / "model-a"
    model_b = tmp_path / "model-b"
    model_a.mkdir()
    model_b.mkdir()
    env_a = _ready_env(tmp_path, model_dir=model_a)
    env_b = {**env_a, HF_TTS_MODEL: str(model_b)}

    # Initial synth with model A writes scenes 1..3; delete scene 3's record entry to test unrecorded continuation too.
    rec_init = Recorder()
    code, err = run(tmp_path, rec_init, env=env_a, model=MODEL, voice="serena", language=None)
    assert code == 0, err
    record_path = tmp_path / "out" / "synth_record.json"
    doc = json.loads(record_path.read_text(encoding="utf-8"))
    assert [e["model_ref"] for e in doc["scenes"]] == [str(model_a)] * 3
    doc["scenes"] = doc["scenes"][:2]
    record_path.write_text(json.dumps(doc), encoding="utf-8")

    # Re-voicing recorded scene 1 with model B refuses before calling provider_factory.
    rec_existing = Recorder()
    code_e, err_e = run(tmp_path, rec_existing, env=env_b, model=MODEL, voice="serena", language=None, scene=1)
    assert code_e == 1 and "model_ref" in err_e
    assert rec_existing.models == []

    # Voicing unrecorded scene 3 with model B ALSO refuses before calling provider_factory.
    rec_unrecorded = Recorder()
    code_u, err_u = run(tmp_path, rec_unrecorded, env=env_b, model=MODEL, voice="serena", language=None, scene=3)
    assert code_u == 1 and "model_ref" in err_u
    assert rec_unrecorded.models == []

    # Positive control: voicing unrecorded scene 3 with model A succeeds.
    rec_ok = Recorder()
    code_ok, err_ok = run(tmp_path, rec_ok, env=env_a, model=MODEL, voice="serena", language=None, scene=3)
    assert code_ok == 0, err_ok
    assert rec_ok.models == [MODEL]


def test_p0_run_synth_pins_single_model_ref_snapshot_across_tools_env_mutation(tmp_path, monkeypatch):
    # P0: mutating tools.env from A to B between run_preflight and provider_factory still launches A and records A.
    model_a = tmp_path / "model-a"
    model_b = tmp_path / "model-b"
    model_a.mkdir()
    model_b.mkdir()
    user_bin = tmp_path / "user-bin"
    fake_tool(user_bin, HF_TTS_COMMAND, "sys.exit(0)")
    tools_file = tmp_path / "tools.env"
    tools_file.write_text(f"{HF_TTS_MODEL}='{model_a}'\n", encoding="utf-8")
    env = win_env(
        {
            "PATH": str(user_bin),
            "HOME": str(tmp_path),
            "SCENEVOICE_TOOLS_FILE": str(tools_file),
        }
    )

    real_preflight = sys.modules["scenevoice.synth.run_synth"].run_preflight

    def mutating_preflight(*args, **kwargs):
        result = real_preflight(*args, **kwargs)
        tools_file.write_text(f"{HF_TTS_MODEL}='{model_b}'\n", encoding="utf-8")
        return result

    monkeypatch.setattr(sys.modules["scenevoice.synth.run_synth"], "run_preflight", mutating_preflight)

    rec = Recorder()
    code, err = run(tmp_path, rec, env=env, model=MODEL, voice="serena", language=None)
    assert code == 0, err
    assert len(rec.envs) == 1
    assert rec.envs[0].get(HF_TTS_MODEL) == str(model_a)
    doc = json.loads((tmp_path / "out" / "synth_record.json").read_text(encoding="utf-8"))
    assert all(e["model_ref"] == str(model_a) for e in doc["scenes"])
