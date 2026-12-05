"""Piper provider factory with a fake `piper` executable (no real piper, no model, no network). WS60 slice D."""

import io
import math
import sys
import wave
from pathlib import Path

import numpy as np
import pytest
from run_synth_helper import Recorder, run
from scipy.io import wavfile
from tools_helper import fake_tool, tool_env

from scenevoice.synth import ProviderError, ProviderRequest, validate_audio
from scenevoice.synth.make_piper_provider import make_piper_provider
from scenevoice.tools.run import RUN_PREFIX
from scenevoice.web import failure_from_events, parse_event_line
from scenevoice.web.run_runs import RUN_FAILURE

MODEL = "piper"
CEILING = 10 ** (-1 / 20)


def _wav_22k(peak: float = 0.5) -> bytes:
    t = np.arange(22050, dtype=np.float32) / 22050.0
    pcm = np.rint(peak * np.sin(2 * math.pi * 440.0 * t) * 32767).astype("<i2")
    buf = io.BytesIO()
    wavfile.write(buf, 22050, pcm)
    return buf.getvalue()


def _setup_env(tmp_path: Path, *, wav_bytes: bytes | None = None, exit_code: int = 0) -> tuple[dict[str, str], Path]:
    user_bin = tmp_path / "user-bin"
    log = tmp_path / "piper_cwd.log"
    payload = tmp_path / "payload.wav"
    payload.write_bytes(_wav_22k() if wav_bytes is None else wav_bytes)
    fake_tool(
        user_bin,
        "piper",
        f"open({str(log)!r}, 'a').write(os.getcwd() + '\\n')\n"
        "out = sys.argv[sys.argv.index('-f') + 1]\n"
        f"open(out, 'wb').write(open({str(payload)!r}, 'rb').read())\n"
        f"sys.exit({exit_code})\n",
    )
    voices_dir = tmp_path / "voices"
    voices_dir.mkdir(parents=True, exist_ok=True)
    for name in ("en_US-lessac-medium", "en_GB-alan-medium"):
        (voices_dir / f"{name}.onnx").write_bytes(b"onnx")
        (voices_dir / f"{name}.onnx.json").write_text("{}", encoding="utf-8")
    env = tool_env({
        "PATH": str(user_bin),
        "SCENEVOICE_PIPER_VOICES_DIR": str(voices_dir),
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    })
    return env, log


def _request(voice: str = "en_US-lessac-medium", body: str = "hello") -> ProviderRequest:
    return ProviderRequest(body, "before", "after", voice, None, None)


def test_p1_piper_provider_runs_inside_project_dir_cleans_up_and_delivers_valid_24k_wav(tmp_path):
    # P1: run outputs go to a temp folder inside DIR (also cwd), removed in finally; output is 24 kHz mono <= -1 dBFS.
    env, log = _setup_env(tmp_path, wav_bytes=_wav_22k(peak=1.0))
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    provider = make_piper_provider(env, MODEL, directory=project_dir)

    audio = provider(_request())
    assert validate_audio(audio) is None
    with wave.open(io.BytesIO(audio.wav), "rb") as reader:
        assert (reader.getnchannels(), reader.getsampwidth(), reader.getframerate()) == (1, 2, 24000)
        pcm = np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")
    assert float(np.max(np.abs(pcm))) / 32767.0 <= CEILING + 1e-4

    cwds = log.read_text(encoding="utf-8").splitlines()
    assert len(cwds) == 1 and Path(cwds[0]).parent == project_dir.resolve()
    assert Path(cwds[0]).name.startswith(RUN_PREFIX)
    assert not list(project_dir.iterdir())


def test_p1_blank_text_is_refused_before_calling_piper(tmp_path):
    # P1: refuse blank text before calling any voice command.
    env, log = _setup_env(tmp_path)
    provider = make_piper_provider(env, MODEL)
    with pytest.raises(ProviderError) as caught:
        provider(_request(body="  \n "))
    assert caught.value.kind == "invalid_input"
    assert not log.exists()


def test_p1_missing_voice_in_voices_dir_fails_with_provider_error(tmp_path):
    # P1 (read outside workspace): a voice absent from SCENEVOICE_PIPER_VOICES_DIR (including ../) raises invalid_input.
    env, _ = _setup_env(tmp_path)
    provider = make_piper_provider(env, MODEL)
    with pytest.raises(ProviderError, match="en_US-ryan-high") as caught:
        provider(_request(voice="en_US-ryan-high"))
    assert caught.value.kind == "invalid_input"
    with pytest.raises(ProviderError) as traversal:
        provider(_request(voice="../escape"))
    assert traversal.value.kind == "invalid_input"


def test_p1_unready_piper_fails_at_factory_creation(tmp_path):
    # P1: missing piper command or voices dir fails with ProviderError at factory creation.
    with pytest.raises(ProviderError, match="SCENEVOICE_PIPER_VOICES_DIR"):
        make_piper_provider(
            {"PATH": str(_setup_env(tmp_path)[0]["PATH"]), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")},
            MODEL,
        )


def test_p1_could_not_start_reaches_web_job_as_invalid_input(tmp_path):
    # P1: failure class stays invalid_input for "could not start" so the web can show the sentence.
    env, _ = _setup_env(tmp_path)
    if sys.platform == "win32":
        (Path(env["PATH"]) / "piper.cmd").unlink()
        (Path(env["PATH"]) / "piper.exe").write_bytes(b"not a valid PE\x00")
    else:
        broken = Path(env["PATH"]) / "piper"
        broken.write_text("#!/nonexistent/interpreter\n", encoding="utf-8")

    def factory(f_env, model, *, directory):
        return make_piper_provider(f_env, model, directory=directory)

    stderr = io.StringIO()
    rec = Recorder()
    rec.factory = factory  # type: ignore[method-assign]
    code, _ = run(tmp_path, rec, env=env, model=MODEL, voice="en_US-lessac-medium", language=None, stderr=stderr, progress_mode="json")
    assert code == 1
    events = [e for e in (parse_event_line(line) for line in stderr.getvalue().splitlines()) if e is not None]
    failure = failure_from_events(events, outcome="failed", message=RUN_FAILURE)
    assert failure is not None and failure["kind"] == "invalid_input"
    assert "could not be started" in failure["message"]
