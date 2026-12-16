"""Offline P0 tests for scenevoice-local CLI (setup, status, serve, READY fd-1, signals)."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from scenevoice_local import cli
from scenevoice_local.discovery import ASR_MARKER_FILES, ASR_REPO_DIR_NAME
from scenevoice_local.paths import (
    ESPEAK_MARKER_FILES,
    ESPEAK_MAX_PATH_LEN,
    asr_models_dir,
    espeak_data_dir,
    tts_models_dir,
    write_config,
)
from scenevoice_local.setup_models import SetupError, SetupResult

REPO_ROOT = Path(__file__).resolve().parents[2]
PKG_SRC = REPO_ROOT / "packages" / "scenevoice-local" / "src"


@pytest.fixture
def short_tmp() -> Iterator[Path]:
    """Short temp directory so <dir>/espeak-ng-data stays well below 140 chars on macOS/Windows."""
    with tempfile.TemporaryDirectory(prefix="svl-") as d:
        yield Path(d)


def _encode_varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _encode_ld(field_num: int, payload: bytes) -> bytes:
    tag = (field_num << 3) | 2
    return _encode_varint(tag) + _encode_varint(len(payload)) + payload


def _encode_onnx_bytes(metadata: dict[str, str]) -> bytes:
    parts = bytearray()
    parts += _encode_varint((1 << 3) | 0) + _encode_varint(8)
    for key, value in metadata.items():
        entry = _encode_ld(1, key.encode("utf-8")) + _encode_ld(2, value.encode("utf-8"))
        parts += _encode_ld(14, entry)
    return bytes(parts)


def _write_tts_pack(
    data_dir: Path,
    dir_name: str,
    *,
    model_type: str = "kokoro",
    speakers: str = "af_heart,am_adam",
    voices_required: bool = True,
    sample_rate: int = 24000,
) -> Path:
    model_dir = tts_models_dir(data_dir) / dir_name
    model_dir.mkdir(parents=True, exist_ok=True)
    meta: dict[str, str] = {
        "model_type": model_type,
        "sample_rate": str(sample_rate),
        "voice": "en-us",
    }
    if speakers:
        names = [s.strip() for s in speakers.split(",") if s.strip()]
        meta["n_speakers"] = str(len(names))
        meta["speaker_names"] = ",".join(names)
        meta["speaker2id"] = ",".join(f"{name}->{idx}" for idx, name in enumerate(names))
    else:
        meta["n_speakers"] = "1"
    (model_dir / "model.onnx").write_bytes(_encode_onnx_bytes(meta))
    (model_dir / "tokens.txt").write_text("a 0\n", encoding="utf-8")
    if voices_required:
        (model_dir / "voices.bin").write_bytes(b"voices")
    return model_dir


def _make_espeak(data_dir: Path) -> Path:
    edir = espeak_data_dir(data_dir)
    edir.mkdir(parents=True, exist_ok=True)
    for marker in ESPEAK_MARKER_FILES:
        (edir / marker).write_bytes(b"ok")
    return edir


def _make_asr(data_dir: Path) -> Path:
    snap = asr_models_dir(data_dir) / ASR_REPO_DIR_NAME / "snapshots" / "rev1"
    snap.mkdir(parents=True, exist_ok=True)
    for marker in ASR_MARKER_FILES:
        (snap / marker).write_bytes(b"ok")
    return snap


def _write_noisy_sitecustomize(site_dir: Path) -> None:
    """Inject stub ML modules that emit native fd-1 + Python stdout noise on load/serve."""
    site_dir.mkdir(parents=True, exist_ok=True)
    (site_dir / "sitecustomize.py").write_text(
        """
import os
import sys
import types


class _FakeAudio:
    def __init__(self):
        self.samples = [0.0] * 240
        self.sample_rate = 24000


class _FakeOfflineTts:
    def __init__(self, _cfg):
        os.write(1, b"native-tts-load-noise\\n")
        print("python-tts-load-noise")

    def generate(self, _text, _cfg):
        os.write(1, b"native-tts-synth-noise\\n")
        print("python-tts-synth-noise")
        return _FakeAudio()


class _FakeGenConfig:
    def __init__(self):
        self.sid = 0
        self.speed = 1.0
        self.phoneme_codepoints = []


sherpa = types.ModuleType("sherpa_onnx")
sherpa.OfflineTtsKokoroModelConfig = lambda **kw: kw
sherpa.OfflineTtsKittenModelConfig = lambda **kw: kw
sherpa.OfflineTtsVitsModelConfig = lambda **kw: kw
sherpa.OfflineTtsModelConfig = lambda **kw: kw
sherpa.OfflineTtsConfig = lambda **kw: kw
sherpa.OfflineTts = _FakeOfflineTts
sherpa.GenerationConfig = _FakeGenConfig
sys.modules["sherpa_onnx"] = sherpa


class _FakeWhisperModel:
    def __init__(self, *args, **kwargs):
        os.write(1, b"native-asr-load-noise\\n")
        print("python-asr-load-noise")

    def transcribe(self, _audio, word_timestamps=True):
        return [], None


fw = types.ModuleType("faster_whisper")
fw.WhisperModel = _FakeWhisperModel
sys.modules["faster_whisper"] = fw
""".lstrip(),
        encoding="utf-8",
    )


def test_p0_status_json_empty_data_dir(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """P0: `status --json` on an empty/uninitialized data dir exits 0 with ok=true and empty state."""
    empty_dir = tmp_path / "uninitialized"
    rc = cli.main(["status", "--json", "--data-dir", str(empty_dir)])
    captured = capsys.readouterr()

    assert rc == 0
    payload = json.loads(captured.out)
    assert payload == {
        "ok": True,
        "data_dir": str(empty_dir),
        "espeak_data_dir": str(espeak_data_dir(empty_dir)),
        "espeak_ready": False,
        "default_tts": None,
        "tts_models": [],
        "asr": {
            "id": "base.en",
            "ready": False,
            "path": str(asr_models_dir(empty_dir)),
        },
    }


def test_p0_status_json_populated_and_selected_tts_model(
    short_tmp: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """P0: `status --json --tts-model` returns selected_tts on valid pack/dir and exit 1 + ok=false on missing."""
    data_dir = short_tmp / "data"
    kokoro_dir = _write_tts_pack(data_dir, "kokoro-en-v0_19", model_type="kokoro")
    kitten_dir = _write_tts_pack(data_dir, "kitten-nano-en-v0_8-int8", model_type="kitten-tts", speakers="expr-voice-2-f")
    _make_espeak(data_dir)
    _make_asr(data_dir)

    rc = cli.main(["status", "--json", "--tts-model", "kitten", "--data-dir", str(data_dir)])
    captured = capsys.readouterr()
    assert rc == 0
    payload = json.loads(captured.out)
    assert payload["ok"] is True
    assert payload["espeak_ready"] is True
    assert payload["asr"]["ready"] is True
    assert payload["default_tts"] == "kokoro-en-v0_19"
    assert len(payload["tts_models"]) == 2
    assert payload["selected_tts"] == {
        "id": "kitten-nano-en-v0_8-int8",
        "pack": "kitten",
        "path": str(kitten_dir),
        "model_type": "kitten-tts",
        "language": "en-us",
        "sample_rate": 24000,
        "speakers": ["expr-voice-2-f"],
        "default_speaker": "expr-voice-2-f",
        "supports_instructions": False,
        "supports_cloning": False,
        "requires_espeak": True,
        "default": False,
    }
    kokoro_entry = next(m for m in payload["tts_models"] if m["id"] == "kokoro-en-v0_19")
    assert kokoro_entry["path"] == str(kokoro_dir)
    assert kokoro_entry["default"] is True
    assert kokoro_entry["supports_instructions"] is False

    # Missing --tts-model -> exit 1, ok=false, single-line error
    rc_bad = cli.main(["status", "--json", "--tts-model", "nonexistent-pack", "--data-dir", str(data_dir)])
    captured_bad = capsys.readouterr()
    assert rc_bad == 1
    bad_payload = json.loads(captured_bad.out)
    assert bad_payload["ok"] is False
    assert isinstance(bad_payload["error"], str) and bad_payload["error"]
    assert "\n" not in bad_payload["error"]

    # Human-readable mode without --json on missing model also exits 1 with output
    rc_human = cli.main(["status", "--tts-model", "nonexistent-pack", "--data-dir", str(data_dir)])
    captured_human = capsys.readouterr()
    assert rc_human == 1
    assert "nonexistent-pack" in (captured_human.out + captured_human.err)


def test_p0_status_zero_ml_imports_in_clean_subprocess(short_tmp: Path) -> None:
    """P0: `status --json` runs strictly offline without importing any ML library."""
    data_dir = short_tmp / "data"
    _write_tts_pack(data_dir, "kokoro-en-v0_19", model_type="kokoro")
    _make_espeak(data_dir)
    _make_asr(data_dir)

    probe = (
        "import json, sys; "
        "from scenevoice_local.cli import main; "
        f"rc = main(['status', '--json', '--data-dir', {str(data_dir)!r}]); "
        "ml = [m for m in ('sherpa_onnx', 'espeakng_loader', 'phonemizer', 'faster_whisper', 'scenevoice') if m in sys.modules]; "
        "print('ML_LOADED=' + json.dumps(ml)); "
        "raise SystemExit(rc)"
    )
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PKG_SRC)
    proc = subprocess.run(
        [sys.executable, "-c", probe],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 2
    status_payload = json.loads(lines[0])
    assert status_payload["ok"] is True
    assert lines[1] == "ML_LOADED=[]"


def test_p0_setup_cli_forwards_args_and_handles_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """P0: `setup` parses --voice-pack, --skip-asr, --force, --data-dir and emits single-line stderr on error."""
    import scenevoice_local.setup_models as setup_models

    recorded: dict[str, Any] = {}

    def _fake_run_setup(**kwargs: Any) -> SetupResult:
        recorded.update(kwargs)
        return SetupResult(
            data_dir=Path(kwargs["data_dir"]),
            tts_pack=kwargs["tts"],
            tts_model_id="kitten-nano-en-v0_8-int8",
            tts_downloaded=True,
            espeak_staged=True,
            asr_downloaded=False,
            asr_skipped=kwargs["skip_asr"],
            default_tts="kitten-nano-en-v0_8-int8",
        )

    monkeypatch.setattr(setup_models, "run_setup", _fake_run_setup)
    rc = cli.main(
        [
            "setup",
            "--voice-pack",
            "kitten",
            "--skip-asr",
            "--force",
            "--data-dir",
            str(tmp_path / "custom"),
        ]
    )
    assert rc == 0
    assert recorded == {
        "data_dir": str(tmp_path / "custom"),
        "tts": "kitten",
        "skip_asr": True,
        "force": True,
    }

    def _failing_run_setup(**_kwargs: Any) -> SetupResult:
        raise SetupError("line one\nline two failure")

    monkeypatch.setattr(setup_models, "run_setup", _failing_run_setup)
    rc_fail = cli.main(["setup", "--voice-pack", "piper", "--data-dir", str(tmp_path / "custom")])
    captured = capsys.readouterr()
    assert rc_fail == 1
    err_lines = [line for line in captured.err.splitlines() if line.strip()]
    assert len(err_lines) == 1
    assert "line one" in err_lines[0] and "line two failure" in err_lines[0]


def test_p0_serve_mode_scoped_eager_loading_and_fail_fast(
    short_tmp: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """P0: `serve` loads only TTS in tts mode, only ASR in asr mode, both in all mode, failing fast if missing."""
    import scenevoice_local.asr_engine as asr_mod
    import scenevoice_local.server as server_mod
    import scenevoice_local.tts_engine as tts_mod

    data_dir = short_tmp / "data"
    _write_tts_pack(data_dir, "kokoro-en-v0_19", model_type="kokoro")
    _make_espeak(data_dir)
    _make_asr(data_dir)

    events: list[str] = []

    class _FakeTtsEngine:
        def __init__(self, model: Any, edir: Path) -> None:
            events.append(f"tts:{model.id}")
            self.model = model
            self.espeak_data_dir = edir

    class _FakeAsrEngine:
        def __init__(self, ddir: Path) -> None:
            events.append(f"asr:{ddir}")

    class _FakeServer:
        server_port = 43210

        def __init__(self, **kwargs: Any) -> None:
            events.append(f"server:{kwargs['mode']}")

        def serve_forever(self) -> None:
            return

        def shutdown(self) -> None:
            return

        def server_close(self) -> None:
            events.append("closed")

    monkeypatch.setattr(tts_mod, "TtsEngine", _FakeTtsEngine)
    monkeypatch.setattr(asr_mod, "AsrEngine", _FakeAsrEngine)
    monkeypatch.setattr(server_mod, "create_server", lambda **kw: _FakeServer(**kw))

    # tts mode loads only TTS
    events.clear()
    assert cli.main(["serve", "--mode", "tts", "--data-dir", str(data_dir)]) == 0
    assert events == ["tts:kokoro-en-v0_19", "server:tts", "closed"]

    # asr mode loads only ASR
    events.clear()
    assert cli.main(["serve", "--mode", "asr", "--data-dir", str(data_dir)]) == 0
    assert events == [f"asr:{data_dir}", "server:asr", "closed"]

    # all mode loads both
    events.clear()
    assert cli.main(["serve", "--mode", "all", "--data-dir", str(data_dir)]) == 0
    assert events == ["tts:kokoro-en-v0_19", f"asr:{data_dir}", "server:all", "closed"]

    # all mode fails fast when ASR is missing (real AsrEngine check)
    no_asr_dir = short_tmp / "no-asr"
    _write_tts_pack(no_asr_dir, "kokoro-en-v0_19", model_type="kokoro")
    _make_espeak(no_asr_dir)

    class _MissingAsrEngine:
        def __init__(self, ddir: Path) -> None:
            raise FileNotFoundError(f"ASR model cache not ready under {ddir}")

    monkeypatch.setattr(asr_mod, "AsrEngine", _MissingAsrEngine)
    events.clear()
    rc_fail = cli.main(["serve", "--mode", "all", "--data-dir", str(no_asr_dir)])
    captured = capsys.readouterr()
    assert rc_fail == 1
    assert "server:all" not in events
    assert "ASR model cache not ready" in captured.err


def test_p0_serve_default_tts_fallback_order_and_empty_cache_hint(
    short_tmp: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """P0: `serve` follows default TTS fallback order (config -> kokoro -> kitten -> piper -> sorted) and hints setup on empty."""
    import scenevoice_local.server as server_mod
    import scenevoice_local.tts_engine as tts_mod

    chosen: list[str] = []

    class _CaptureTts:
        def __init__(self, model: Any, _edir: Path) -> None:
            chosen.append(model.id)
            self.model = model

    class _NoopServer:
        server_port = 40001

        def serve_forever(self) -> None:
            return

        def shutdown(self) -> None:
            return

        def server_close(self) -> None:
            return

    monkeypatch.setattr(tts_mod, "TtsEngine", _CaptureTts)
    monkeypatch.setattr(server_mod, "create_server", lambda **_kw: _NoopServer())

    # Empty cache fails fast with scenevoice-local setup hint
    empty_dir = short_tmp / "empty"
    _make_espeak(empty_dir)
    rc_empty = cli.main(["serve", "--mode", "tts", "--data-dir", str(empty_dir)])
    captured = capsys.readouterr()
    assert rc_empty == 1
    assert "scenevoice-local setup" in captured.err

    # Fallback order: sorted custom -> piper -> kitten -> kokoro -> config.json["default_tts"]
    data_dir = short_tmp / "fb"
    _make_espeak(data_dir)
    _write_tts_pack(data_dir, "z-custom", model_type="vits", speakers="", voices_required=False)
    _write_tts_pack(data_dir, "a-custom", model_type="vits", speakers="", voices_required=False)
    assert cli.main(["serve", "--mode", "tts", "--data-dir", str(data_dir)]) == 0
    assert chosen[-1] == "a-custom"

    _write_tts_pack(data_dir, "vits-piper-en_US-lessac-medium", model_type="vits", speakers="", voices_required=False)
    assert cli.main(["serve", "--mode", "tts", "--data-dir", str(data_dir)]) == 0
    assert chosen[-1] == "vits-piper-en_US-lessac-medium"

    _write_tts_pack(data_dir, "kitten-nano-en-v0_8-int8", model_type="kitten-tts", speakers="expr-voice-2-f")
    assert cli.main(["serve", "--mode", "tts", "--data-dir", str(data_dir)]) == 0
    assert chosen[-1] == "kitten-nano-en-v0_8-int8"

    _write_tts_pack(data_dir, "kokoro-en-v0_19", model_type="kokoro")
    assert cli.main(["serve", "--mode", "tts", "--data-dir", str(data_dir)]) == 0
    assert chosen[-1] == "kokoro-en-v0_19"

    write_config(data_dir, {"default_tts": "vits-piper-en_US-lessac-medium"})
    assert cli.main(["serve", "--mode", "tts", "--data-dir", str(data_dir)]) == 0
    assert chosen[-1] == "vits-piper-en_US-lessac-medium"


def test_p0_serve_espeak_precheck_fails_fast_before_tts_load(
    short_tmp: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """P0: `serve` pre-checks espeak_ready before TtsEngine init (missing, symlink, and >140 chars)."""
    import scenevoice_local.tts_engine as tts_mod

    tts_called = False

    class _BoomTts:
        def __init__(self, *_args: Any, **_kwargs: Any) -> None:
            nonlocal tts_called
            tts_called = True

    monkeypatch.setattr(tts_mod, "TtsEngine", _BoomTts)

    # 1. Missing espeak-ng-data
    missing_dir = short_tmp / "m"
    _write_tts_pack(missing_dir, "kokoro-en-v0_19", model_type="kokoro")
    rc1 = cli.main(["serve", "--mode", "tts", "--data-dir", str(missing_dir)])
    err1 = capsys.readouterr().err
    assert rc1 == 1
    assert not tts_called
    assert "scenevoice-local setup" in err1

    # 2. Symlink espeak-ng-data (symlink creation requires elevated privileges on win32)
    if sys.platform != "win32":
        real_espeak = short_tmp / "re"
        real_espeak.mkdir()
        for marker in ESPEAK_MARKER_FILES:
            (real_espeak / marker).write_bytes(b"ok")
        sym_dir = short_tmp / "s"
        _write_tts_pack(sym_dir, "kokoro-en-v0_19", model_type="kokoro")
        espeak_data_dir(sym_dir).symlink_to(real_espeak)
        rc2 = cli.main(["serve", "--mode", "tts", "--data-dir", str(sym_dir)])
        err2 = capsys.readouterr().err
        assert rc2 == 1
        assert not tts_called
        assert "symlink" in err2.lower()

    # 3. Path > ESPEAK_MAX_PATH_LEN (140 chars), bounded so Windows runners stay below 260-char MAX_PATH
    long_dir = short_tmp
    while len(str(espeak_data_dir(long_dir).resolve())) <= ESPEAK_MAX_PATH_LEN:
        long_dir = long_dir / ("a" * 20)
    assert len(str(espeak_data_dir(long_dir).resolve())) > ESPEAK_MAX_PATH_LEN
    _write_tts_pack(long_dir, "kokoro-en-v0_19", model_type="kokoro")
    _make_espeak(long_dir)
    rc3 = cli.main(["serve", "--mode", "tts", "--data-dir", str(long_dir)])
    err3 = capsys.readouterr().err
    assert rc3 == 1
    assert not tts_called
    assert "SCENEVOICE_LOCAL_DATA_DIR" in err3


def test_p0_serve_fd1_stdout_isolation_and_ready_handshake(short_tmp: Path) -> None:
    """P0: Native os.write(1, ...) and Python print() go to stderr while stdout pipe has ONLY READY line."""
    data_dir = short_tmp / "data"
    _write_tts_pack(data_dir, "kokoro-en-v0_19", model_type="kokoro")
    _make_espeak(data_dir)
    _make_asr(data_dir)

    site_dir = short_tmp / "site"
    _write_noisy_sitecustomize(site_dir)

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(site_dir), str(PKG_SRC)])

    proc = subprocess.Popen(
        [sys.executable, "-m", "scenevoice_local", "serve", "--mode", "all", "--port", "0", "--data-dir", str(data_dir)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        ready_line = proc.stdout.readline()
        assert ready_line.startswith("READY http://127.0.0.1:")
        assert ready_line.endswith("\n")
        port = int(ready_line.strip().rsplit(":", 1)[1])
        assert 1 <= port <= 65535

        if sys.platform == "win32":
            proc.terminate()
        else:
            proc.send_signal(signal.SIGTERM)
        remaining_out, err_out = proc.communicate(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    assert remaining_out == ""
    assert "native-tts-load-noise" in err_out
    assert "python-tts-load-noise" in err_out
    assert "native-asr-load-noise" in err_out
    assert "python-asr-load-noise" in err_out


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM calls TerminateProcess on Windows")
def test_p0_serve_posix_sigterm_graceful_exit_zero(short_tmp: Path) -> None:
    """P0: On POSIX, SIGTERM after READY shuts down the server cleanly with exit code 0."""
    data_dir = short_tmp / "data"
    _write_tts_pack(data_dir, "kokoro-en-v0_19", model_type="kokoro")
    _make_espeak(data_dir)
    _make_asr(data_dir)

    site_dir = short_tmp / "site"
    _write_noisy_sitecustomize(site_dir)

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(site_dir), str(PKG_SRC)])

    proc = subprocess.Popen(
        [sys.executable, "-m", "scenevoice_local", "serve", "--mode", "all", "--port", "0", "--data-dir", str(data_dir)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None
        ready_line = proc.stdout.readline()
        assert ready_line.startswith("READY http://127.0.0.1:")
        proc.send_signal(signal.SIGTERM)
        remaining_out, _err_out = proc.communicate(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    assert remaining_out == ""
    assert proc.returncode == 0


def test_p0_serve_signal_handler_registration_shutdown_and_fd_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """P0: Cross-platform SIGINT/SIGTERM/SIGBREAK handler triggers daemon server.shutdown(), closes socket, restores fd 1."""
    import scenevoice_local.asr_engine as asr_mod
    import scenevoice_local.server as server_mod

    data_dir = tmp_path / "data"
    _make_asr(data_dir)

    class _FakeAsr:
        def __init__(self, _ddir: Path) -> None:
            return

    shutdown_event = threading.Event()
    shutdown_threads: list[tuple[bool, bool]] = []
    closed = False
    registered: dict[int, Any] = {}
    restored: list[int] = []

    fake_sigbreak = 21
    monkeypatch.setattr(signal, "SIGBREAK", fake_sigbreak, raising=False)

    real_signal = signal.signal

    def _fake_signal(signum: int, handler: Any) -> Any:
        if signum in (signal.SIGINT, signal.SIGTERM, fake_sigbreak):
            if callable(handler):
                registered[signum] = handler
            else:
                restored.append(signum)
            return f"prev-{signum}"
        return real_signal(signum, handler)

    monkeypatch.setattr(signal, "signal", _fake_signal)

    class _BlockingServer:
        server_port = 45678

        def serve_forever(self) -> None:
            # Trigger the registered SIGBREAK handler from main thread as OS would
            handler = registered[fake_sigbreak]
            handler(fake_sigbreak, None)
            assert shutdown_event.wait(timeout=5.0), "server.shutdown() was not called"

        def shutdown(self) -> None:
            t = threading.current_thread()
            shutdown_threads.append((t is not threading.main_thread(), t.daemon))
            shutdown_event.set()

        def server_close(self) -> None:
            nonlocal closed
            closed = True

    monkeypatch.setattr(asr_mod, "AsrEngine", _FakeAsr)
    monkeypatch.setattr(server_mod, "create_server", lambda **_kw: _BlockingServer())

    before_stat = os.fstat(1)
    rc = cli.main(["serve", "--mode", "asr", "--data-dir", str(data_dir)])
    after_stat = os.fstat(1)

    assert rc == 0
    assert signal.SIGINT in registered
    assert signal.SIGTERM in registered
    assert fake_sigbreak in registered
    assert shutdown_threads == [(True, True)], "shutdown() must run on a daemon non-main thread"
    assert closed is True
    assert set(restored) >= {signal.SIGINT, signal.SIGTERM, fake_sigbreak}
    assert (before_stat.st_dev, before_stat.st_ino) == (after_stat.st_dev, after_stat.st_ino)
    # Also allow time for daemon thread exit without flakiness
    time.sleep(0.01)


def test_p0_status_json_and_serve_pocket_without_espeak(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """P0: status --json emits Pocket capability fields and serve starts Pocket without espeak-ng-data or <=140-char path."""
    import scenevoice_local.server as server_mod
    import scenevoice_local.tts_engine as tts_mod

    # Build a data_dir with path > ESPEAK_MAX_PATH_LEN and NO espeak-ng-data
    data_dir = tmp_path
    while len(str(espeak_data_dir(data_dir).resolve())) <= ESPEAK_MAX_PATH_LEN:
        data_dir = data_dir / ("p" * 25)
    pocket_dir = tts_models_dir(data_dir) / "sherpa-onnx-pocket-tts-int8-2026-01-26"
    pocket_dir.mkdir(parents=True)
    for stem in ("lm_flow", "lm_main", "encoder", "decoder", "text_conditioner"):
        (pocket_dir / f"{stem}.int8.onnx").write_bytes(b"")
    (pocket_dir / "vocab.json").write_text("{}", encoding="utf-8")
    (pocket_dir / "token_scores.json").write_text("{}", encoding="utf-8")

    rc_status = cli.main(["status", "--json", "--tts-model", "pocket", "--data-dir", str(data_dir)])
    out_status = capsys.readouterr().out
    assert rc_status == 0
    payload = json.loads(out_status)
    assert payload["ok"] is True
    assert payload["espeak_ready"] is False
    assert payload["selected_tts"] == {
        "id": "sherpa-onnx-pocket-tts-int8-2026-01-26",
        "pack": "pocket",
        "path": str(pocket_dir),
        "model_type": "pocket",
        "language": "en-us",
        "sample_rate": 24000,
        "speakers": [],
        "default_speaker": None,
        "supports_instructions": False,
        "supports_cloning": True,
        "requires_espeak": False,
        "default": True,
    }

    init_args: list[tuple[str, Path | None]] = []

    class _FakePocketTts:
        def __init__(self, model: Any, edir: Path | None = None) -> None:
            init_args.append((model.id, edir))
            self.model = model

    class _NoopServer:
        server_port = 40002

        def serve_forever(self) -> None:
            return

        def shutdown(self) -> None:
            return

        def server_close(self) -> None:
            return

    monkeypatch.setattr(tts_mod, "TtsEngine", _FakePocketTts)
    monkeypatch.setattr(server_mod, "create_server", lambda **_kw: _NoopServer())

    rc_serve = cli.main(["serve", "--mode", "tts", "--tts-model", "pocket", "--data-dir", str(data_dir)])
    assert rc_serve == 0
    assert init_args == [("sherpa-onnx-pocket-tts-int8-2026-01-26", None)]
