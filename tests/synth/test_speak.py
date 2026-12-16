"""P0/P1 and security tests for `run_speak` (Slice A: quick audition CLI core)."""

import io
import json
import os
import stat
import sys
from pathlib import Path

import pytest
from wav_helper import make_wav

from scenevoice.synth import (
    SPEAK_MAX_CHARS,
    ProviderAudio,
    ProviderError,
    ProviderRequest,
    run_speak,
)

VALID_WAV = make_wav()
MODEL_OR = "google/gemini-3.8-flash-lite-tts"
VOICE_OR = "Leda"
SENTINEL = "sk-or-SENTINEL-secret-value-999"


class Recorder:
    def __init__(self, reply=None, *, error: ProviderError | None = None):
        self.calls: list[ProviderRequest] = []
        self.envs: list[dict[str, str]] = []
        self.models: list[str] = []
        self.closed = False
        self._reply = reply if reply is not None else ProviderAudio("audio/wav", VALID_WAV)
        self._error = error

    def __call__(self, env, model, **kwargs):
        self.envs.append(dict(env))
        self.models.append(model)
        rec = self

        class _Prov:
            def __call__(self, request: ProviderRequest) -> ProviderAudio:
                rec.calls.append(request)
                if rec._error is not None:
                    raise rec._error
                return rec._reply

            def close(self) -> None:
                rec.closed = True

        return _Prov()


class _FakeStdin:
    """Text stream with optional .buffer and configurable isatty()."""

    def __init__(self, data: bytes | str, *, tty: bool = False, has_buffer: bool = True):
        self._tty = tty
        self.read_calls: list[int | None] = []
        if has_buffer:
            raw = data.encode("utf-8") if isinstance(data, str) else data
            self.buffer = _TrackedBytesIO(raw, self.read_calls)
        else:
            self._text = io.StringIO(data if isinstance(data, str) else data.decode("utf-8"))

    def isatty(self) -> bool:
        return self._tty

    def read(self, size: int = -1) -> str:
        self.read_calls.append(size)
        return self._text.read(size)


class _TrackedBytesIO(io.BytesIO):
    def __init__(self, raw: bytes, log: list[int | None]):
        super().__init__(raw)
        self._log = log

    def read(self, size: int | None = -1) -> bytes:
        self._log.append(size)
        return super().read(size)


def _run(
    tmp_path: Path,
    rec: Recorder,
    *,
    text: str | None = "Hello world",
    stdin=None,
    env: dict[str, str] | None = None,
    out_path: Path | str | None = None,
    voice: str = VOICE_OR,
    model: str = MODEL_OR,
    instruction: str | None = None,
    dotenv_path: Path | None = None,
    key_file_path: Path | None = None,
    progress_mode: str = "text",
) -> tuple[int, str, Path]:
    out = Path(out_path) if out_path is not None else tmp_path / "clip.wav"
    stderr = io.StringIO()
    proc_env = {"OPENROUTER_API_KEY": "sk-or-test-key"} if env is None else env
    code = run_speak(
        text=text,
        stdin=_FakeStdin("") if stdin is None else stdin,
        process_env=proc_env,
        dotenv_path=dotenv_path or (tmp_path / ".env"),
        out_path=out,
        voice=voice,
        model=model,
        instruction=instruction,
        provider_factory=rec,
        stderr=stderr,
        key_file_path=key_file_path,
        progress_mode=progress_mode,
    )
    return code, stderr.getvalue(), out


def test_p0_speak_writes_single_wav_and_creates_no_pack_files(tmp_path):
    # P0: speak synthesizes one clip to --out, closes provider, and creates no pack artifacts.
    rec = Recorder()
    code, err, out = _run(tmp_path, rec, text="Test clip.", instruction="warm")
    assert code == 0, err
    assert out.read_bytes() == VALID_WAV
    assert "scenevoice speak: OK" in err
    assert rec.closed is True
    assert len(rec.calls) == 1
    assert rec.calls[0] == ProviderRequest("Test clip.", None, None, VOICE_OR, "warm")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["clip.wav"]


def test_p0_speak_overwrites_existing_regular_file_atomically_with_umask_mode(tmp_path):
    # P0: existing regular file is atomically overwritten with normal umask permissions; no .tmp left.
    out = tmp_path / "existing.wav"
    out.write_bytes(b"old-content")
    rec = Recorder()
    code, err, _ = _run(tmp_path, rec, out_path=out)
    assert code == 0, err
    assert out.read_bytes() == VALID_WAV
    assert [p.name for p in tmp_path.iterdir()] == ["existing.wav"]
    if sys.platform != "win32":
        mask = os.umask(0)
        os.umask(mask)
        assert stat.S_IMODE(out.stat().st_mode) == (0o666 & ~mask)


@pytest.mark.parametrize(
    ("text", "stdin", "expected_body"),
    [
        pytest.param("a" * SPEAK_MAX_CHARS, None, "a" * SPEAK_MAX_CHARS, id="exact-max-chars"),
        pytest.param(None, _FakeStdin("Héllo 🎙️"), "Héllo 🎙️", id="stdin-none-utf8-buffer"),
        pytest.param("-", _FakeStdin("from stringio", has_buffer=False), "from stringio", id="stdin-dash-text-fallback"),
    ],
)
def test_p0_speak_text_input_sources_and_utf8_buffer_read(tmp_path, text, stdin, expected_body):
    # P0: exact SPEAK_MAX_CHARS boundary, piped UTF-8 via stdin.buffer, and StringIO fallback all succeed.
    assert SPEAK_MAX_CHARS == 1000
    rec = Recorder()
    code, err, out = _run(tmp_path, rec, text=text, stdin=stdin)
    assert code == 0, err
    assert out.read_bytes() == VALID_WAV
    assert rec.calls[0].body == expected_body


@pytest.mark.parametrize(
    ("text", "stdin", "err_fragment"),
    [
        pytest.param("", _FakeStdin("should not be read"), "blank", id="empty-positional-no-stdin-fallback"),
        pytest.param("   \t\n", None, "blank", id="whitespace-positional"),
        pytest.param("a" * (SPEAK_MAX_CHARS + 1), None, str(SPEAK_MAX_CHARS), id="over-max-chars-positional"),
        pytest.param(None, _FakeStdin("", tty=True), "terminal", id="none-tty-fast-fail"),
        pytest.param("-", _FakeStdin("", tty=True), "terminal", id="dash-tty-fast-fail"),
        pytest.param(None, _FakeStdin(b"\xff\xfe"), "UTF-8", id="stdin-invalid-utf8"),
    ],
)
def test_p0_speak_rejects_invalid_text_and_stdin_before_key_or_provider(tmp_path, text, stdin, err_fragment):
    # P0: invalid text / tty stdin rejected as invalid_input before key file read or provider call.
    broken_keys = tmp_path / "keys.env"
    broken_keys.write_bytes(b"\x00\xffnot-a-key-file")
    rec = Recorder()
    code, err, out = _run(
        tmp_path, rec, text=text, stdin=stdin, env={}, key_file_path=broken_keys, progress_mode="json"
    )
    assert code == 1
    assert rec.calls == [] and not out.exists()
    event = json.loads(err.strip())
    assert event["command"] == "speak"
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"
    assert err_fragment.lower() in event["message"].lower()


def test_p0_speak_bounded_stdin_read_stops_on_oversized_pipe(tmp_path):
    # P0: oversized piped stdin is rejected via bounded read without consuming the whole stream.
    huge = _FakeStdin(b"x" * 100_000)
    rec = Recorder()
    code, err, out = _run(tmp_path, rec, text=None, stdin=huge, progress_mode="json")
    assert code == 1
    assert rec.calls == [] and not out.exists()
    event = json.loads(err.strip())
    assert event["kind"] == "invalid_input"
    assert str(SPEAK_MAX_CHARS) in event["message"]
    assert huge.buffer.tell() < 10_000


@pytest.mark.parametrize(
    "kind",
    [
        "symlink-to-file",
        "dangling-symlink",
        "directory",
        "fifo",
        "missing-parent",
        "file-parent",
        "existing-key-file",
        "uncreated-key-file",
    ],
)
def test_security_write_outside_target_refuses_non_regular_parent_and_key_file(tmp_path, kind):
    # Security (write outside project/workspace): refuse symlinks, dirs, FIFOs, bad parents, and active key file before key/provider.
    if kind in ("symlink-to-file", "dangling-symlink", "fifo") and sys.platform == "win32":
        pytest.skip("POSIX special file test")
    key_path = tmp_path / "keys.env"
    if kind == "symlink-to-file":
        real = tmp_path / "real.wav"
        real.write_bytes(b"keep")
        target = tmp_path / "link.wav"
        target.symlink_to(real)
    elif kind == "dangling-symlink":
        target = tmp_path / "dangling.wav"
        target.symlink_to(tmp_path / "missing.wav")
    elif kind == "directory":
        target = tmp_path / "adir"
        target.mkdir()
    elif kind == "fifo":
        target = tmp_path / "pipe.wav"
        os.mkfifo(target)
    elif kind == "missing-parent":
        target = tmp_path / "no-such-dir" / "clip.wav"
    elif kind == "file-parent":
        parent_file = tmp_path / "not-a-dir"
        parent_file.write_bytes(b"file")
        target = parent_file / "clip.wav"
    elif kind == "existing-key-file":
        key_path.write_text("OPENROUTER_API_KEY=sk-test\n", encoding="utf-8")
        target = key_path
    else:  # uncreated-key-file
        target = key_path

    rec = Recorder()
    code, err, _ = _run(
        tmp_path, rec, out_path=target, env={}, key_file_path=key_path, progress_mode="json"
    )
    assert code == 1
    assert rec.calls == []
    event = json.loads(err.strip())
    assert event["command"] == "speak"
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"
    if kind == "existing-key-file":
        assert key_path.read_text(encoding="utf-8") == "OPENROUTER_API_KEY=sk-test\n"


@pytest.mark.parametrize(
    ("model", "voice", "instruction", "env"),
    [
        pytest.param("unknown-model", "Leda", None, {}, id="unknown-model"),
        pytest.param("local-http", "alloy", None, {"HOME": "/tmp"}, id="unready-local-http"),
        pytest.param(MODEL_OR, "NotAGeminiVoice", None, {}, id="invalid-closed-voice"),
        pytest.param("deepgram-aura-2", "flux-haley-en", None, {}, id="invalid-deepgram-prefix"),
        pytest.param("eleven_flash_v2_5", "v1", "cheerful", {}, id="unsupported-instruction"),
        pytest.param(MODEL_OR, VOICE_OR, "   ", {}, id="blank-instruction"),
    ],
)
def test_p0_speak_validates_model_readiness_voice_and_instruction_before_key_or_provider(
    tmp_path, model, voice, instruction, env
):
    # P0: model, local readiness, voice, and instruction checks fail as invalid_input before key read or provider call.
    broken_keys = tmp_path / "keys.env"
    broken_keys.write_bytes(b"\x00\xffbroken")
    rec = Recorder()
    run_env = dict(env)
    if model == "local-http":
        run_env["SCENEVOICE_TOOLS_FILE"] = str(tmp_path / "missing-tools.env")
    code, err, out = _run(
        tmp_path,
        rec,
        model=model,
        voice=voice,
        instruction=instruction,
        env=run_env,
        key_file_path=broken_keys,
        progress_mode="json",
    )
    assert code == 1
    assert rec.calls == [] and not out.exists()
    event = json.loads(err.strip())
    assert event["command"] == "speak"
    assert event["event"] == "fail"
    assert event["kind"] == "invalid_input"


def test_p0_speak_rejects_invalid_audio_and_leaves_no_partial_wav(tmp_path):
    # P0: validate_audio failure writes no partial WAV and leaves an existing regular file intact.
    out = tmp_path / "clip.wav"
    out.write_bytes(b"original-good-bytes")
    rec = Recorder(reply=ProviderAudio("audio/mpeg", b"not-a-wav"))
    code, err, _ = _run(tmp_path, rec, out_path=out, progress_mode="json")
    assert code == 1
    assert out.read_bytes() == b"original-good-bytes"
    assert [p.name for p in tmp_path.iterdir()] == ["clip.wav"]
    event = json.loads(err.strip())
    assert event["event"] == "fail" and event["kind"] == "other"


def test_security_key_leak_keyless_provider_gets_safe_env_only(tmp_path):
    # Security (key leak): keyless local-http never opens .env or key file and receives only safe env vars.
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"OPENROUTER_API_KEY={SENTINEL}\n", encoding="utf-8")
    keys = tmp_path / "keys.env"
    keys.write_bytes(b"\x00\xffcorrupt-key-file")
    rec = Recorder()
    env = {
        "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8880",
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        "OPENROUTER_API_KEY": SENTINEL,
    }
    code, err, out = _run(
        tmp_path,
        rec,
        model="local-http",
        voice="alloy",
        env=env,
        dotenv_path=dotenv,
        key_file_path=keys,
    )
    assert code == 0, err
    assert out.read_bytes() == VALID_WAV
    assert SENTINEL not in err
    assert SENTINEL not in rec.envs[0].values()
    assert "OPENROUTER_API_KEY" not in rec.envs[0]


@pytest.mark.parametrize("progress_mode", ["text", "json"])
def test_security_key_leak_redacts_keys_in_text_and_json_errors(tmp_path, progress_mode):
    # Security (key leak): process-env and resolved key-file secrets (including whitespace) are redacted from stderr.
    keys = tmp_path / "keys.env"
    keys.write_text(f"OPENROUTER_API_KEY=  {SENTINEL}  \n", encoding="utf-8")
    keys.chmod(0o600)
    rec = Recorder(error=ProviderError(f"upstream failed with {SENTINEL} in body", status=401))
    code, err, _ = _run(
        tmp_path,
        rec,
        env={},
        key_file_path=keys,
        progress_mode=progress_mode,
    )
    assert code == 1
    assert SENTINEL not in err
    assert "[redacted]" in err


def test_p1_speak_json_progress_emits_speak_command_and_failure_kind(tmp_path):
    # P1: --progress json emits command='speak' for both ok and fail (preserving missing_key / bad_key).
    rec = Recorder()
    code, err, _ = _run(tmp_path, rec, env={}, progress_mode="json")
    assert code == 1
    event = json.loads(err.strip())
    assert event["command"] == "speak"
    assert event["event"] == "fail"
    assert event["kind"] == "missing_key"

    code_ok, err_ok, _ = _run(tmp_path, rec, progress_mode="json")
    assert code_ok == 0
    ok_event = json.loads(err_ok.strip())
    assert ok_event["command"] == "speak"
    assert ok_event["event"] == "ok"


def test_p0_speak_never_requests_timestamps_and_rejects_200_json(tmp_path):
    # P0: run_speak leaves want_timestamps=False so OpenRouter never sends timestamp_granularities and rejects 200 application/json.
    from scenevoice.synth import make_openrouter_provider

    seen_payloads: list[dict] = []
    json_200 = (
        Path(__file__).resolve().parent.parent / "fixtures" / "openrouter" / "tts_synthetic_cases.json"
    )
    body_200_json = json.loads(json_200.read_text(encoding="utf-8"))["errors"]["200_json"].encode("utf-8")

    def fake_post(url: str, headers: dict[str, str], body: bytes, timeout: float) -> tuple[str, bytes]:
        seen_payloads.append(json.loads(body.decode("utf-8")))
        return ("application/json", body_200_json)

    def factory(env, m):
        return make_openrouter_provider(env, m, post=fake_post)

    out = tmp_path / "clip.wav"
    stderr = io.StringIO()
    code = run_speak(
        text="Hello.",
        stdin=_FakeStdin(""),
        process_env={"OPENROUTER_API_KEY": "sk-or-test"},
        dotenv_path=tmp_path / ".env",
        out_path=out,
        voice=VOICE_OR,
        model=MODEL_OR,
        instruction=None,
        provider_factory=factory,
        stderr=stderr,
        progress_mode="json",
    )
    assert code == 1
    assert len(seen_payloads) == 1
    assert "timestamp_granularities" not in seen_payloads[0]
    assert not out.exists()
