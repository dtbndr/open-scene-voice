"""End-to-end pause synthesis wiring in synth_scenes and run_synth."""

from __future__ import annotations

import hashlib
import io
import json
import wave

import pytest
from common_helper import Stdin
from wav_helper import make_wav

from scenevoice.synth import (
    PlanScene,
    ProviderAudio,
    ProviderError,
    WordAlignment,
    WordTiming,
    parse_record,
    run_synth,
    synth_scenes,
)
from scenevoice.synth.pause_stitch import STITCH_FRAMES_PER_MS, STITCH_SAMPLE_WIDTH
from scenevoice.synth.pcm_to_wav import pcm_to_wav
from scenevoice.web.read_record import read_record

OPENROUTER_UNMAPPED = "acme/voice-v1"
OPENROUTER_ENV = {"OPENROUTER_API_KEY": "sk-or-test-key"}


def _nonzero_wav(frames: int, sample_byte: int = 0x11) -> bytes:
    return pcm_to_wav(bytes([sample_byte, 0x00]) * frames, sample_rate=24000)


def _read_wav_pcm(path) -> tuple[int, int, int, int, bytes]:
    with wave.open(str(path), "rb") as reader:
        frames = reader.getnframes()
        return (
            reader.getframerate(),
            reader.getnchannels(),
            reader.getsampwidth(),
            frames,
            reader.readframes(frames),
        )


def _write_plan(tmp_path, bodies: dict[int, str], name: str = "plan.json"):
    path = tmp_path / name
    scenes = [{"ordinal": k, "title": f"t{k}", "body": v} for k, v in sorted(bodies.items())]
    path.write_text(json.dumps({"scenes": scenes}), encoding="utf-8")
    return path


def test_p0_run_synth_stitches_pause_wav_and_persists_offset_word_alignment(tmp_path):
    # P0: run_synth with a non-native pause model stitches exact 24 kHz zero-sample silence,
    # hashes the final stitched WAV in synth_record.json, persists offset WordAlignment with
    # clean-stripped text (accepted by parse_record and web/read_record), and preserves ordinal
    # lookup in --scene mode.
    plan_path = _write_plan(
        tmp_path,
        {
            1: "Hello {{pause:500ms}} world.",
            2: "Alpha {{pause:250ms}} beta.",
        },
    )
    chunk_frames = 2400  # 0.1s at 24 kHz
    seen_bodies: list[str] = []

    def factory(_env, _model):
        def provider(request):
            seen_bodies.append(request.body)
            word = request.body.rstrip(".")
            wa = WordAlignment(
                text=request.body,
                words=(WordTiming(word, 0.0, 0.1),),
            )
            return ProviderAudio("audio/wav", _nonzero_wav(chunk_frames), alignment=wa)

        return provider

    out_dir = tmp_path / "out"
    err = io.StringIO()
    code = run_synth(
        plan_path=plan_path,
        stdin=Stdin(tty=True),
        process_env=OPENROUTER_ENV,
        dotenv_path=tmp_path / "missing.env",
        out_dir=out_dir,
        voice="voice-1",
        model=OPENROUTER_UNMAPPED,
        instruction=None,
        provider_factory=factory,
        stderr=err,
    )
    assert code == 0, err.getvalue()
    assert seen_bodies == ["Hello", "world.", "Alpha", "beta."]
    assert f"NOTE scene 1: pause synthesis splits into 2 hosted requests for {OPENROUTER_UNMAPPED}" in err.getvalue()

    wav1_path = out_dir / "audio" / "001.wav"
    rate, channels, width, frames, pcm = _read_wav_pcm(wav1_path)
    pause_frames = 500 * STITCH_FRAMES_PER_MS
    assert (rate, channels, width) == (24000, 1, 2)
    assert frames == chunk_frames + pause_frames + chunk_frames
    silence_start = chunk_frames * STITCH_SAMPLE_WIDTH
    silence_end = (chunk_frames + pause_frames) * STITCH_SAMPLE_WIDTH
    assert pcm[silence_start:silence_end] == bytes(pause_frames * STITCH_SAMPLE_WIDTH)

    record_bytes = (out_dir / "synth_record.json").read_bytes()
    parsed = parse_record(record_bytes)
    assert isinstance(parsed, tuple) and len(parsed) == 2
    assert parsed[0].sha256 == hashlib.sha256(wav1_path.read_bytes()).hexdigest()
    assert parsed[0].alignment == WordAlignment(
        text="Hello world.",
        words=(
            WordTiming("Hello", 0.0, 0.1),
            WordTiming("world", pytest.approx(0.6), pytest.approx(0.7)),
        ),
    )

    web_rec = read_record(out_dir, None)
    assert web_rec.state == "ok"
    assert web_rec.items[0].characters == "Hello world."
    assert web_rec.items[1].characters == "Alpha beta."

    # --scene 2 regeneration looks up stripped_text by ordinal (not index 0).
    seen_bodies.clear()
    err_scene = io.StringIO()
    code_scene = run_synth(
        plan_path=plan_path,
        stdin=Stdin(tty=True),
        process_env=OPENROUTER_ENV,
        dotenv_path=tmp_path / "missing.env",
        out_dir=out_dir,
        voice="voice-1",
        model=OPENROUTER_UNMAPPED,
        instruction=None,
        provider_factory=factory,
        stderr=err_scene,
        scene=2,
    )
    assert code_scene == 0, err_scene.getvalue()
    assert seen_bodies == ["Alpha", "beta."]
    parsed_scene = parse_record((out_dir / "synth_record.json").read_bytes())
    assert isinstance(parsed_scene, tuple) and len(parsed_scene) == 2
    assert parsed_scene[1].alignment is not None
    assert parsed_scene[1].alignment.text == "Alpha beta."


def test_p0_synth_scenes_preserves_elevenlabs_neighbour_texts_and_default_segments_fallback(tmp_path):
    # P0: synth_scenes preserves clean-stripped neighbour_texts from PreflightResult.plan for
    # native-pause scenes and falls back to (SpokenSegment(scene.body),) when scene_segments is omitted.
    (tmp_path / "audio").mkdir()
    plan = (
        PlanScene(1, "t1", "First clean line."),
        PlanScene(2, "t2", "Second clean line."),
        PlanScene(3, "t3", "Third clean line."),
    )
    compiled_scene_2 = PlanScene(2, "t2", 'Second <break time="0.5s" /> clean line.')
    seen = []

    def provider(request):
        seen.append((request.body, request.previous_text, request.next_text))
        return ProviderAudio("audio/wav", make_wav(24))

    err = synth_scenes(
        [compiled_scene_2],
        None,
        "voice-id",
        tmp_path,
        provider,
        lambda _m: None,
        total=3,
        plan=plan,
    )
    assert err is None
    assert seen == [('Second <break time="0.5s" /> clean line.', "First clean line.", "Third clean line.")]


@pytest.mark.parametrize(
    ("second_chunk", "expected_kind", "expected_status"),
    [
        pytest.param(ProviderError("rate limited", status=429), "quota", 429, id="mid-chunk-provider-error"),
        pytest.param(ProviderAudio("audio/wav", make_wav(rate=16000)), "other", None, id="mid-chunk-invalid-audio"),
    ],
)
def test_p0_run_synth_mid_chunk_failure_is_atomic_for_wav_and_record(
    tmp_path, second_chunk, expected_kind, expected_status
):
    # P0: mid-chunk ProviderError or invalid chunk audio writes NO partial WAV and NO synth_record.json entry,
    # and returns Failure preserving kind, status, and scene=ordinal.
    plan_path = _write_plan(tmp_path, {1: "Hello {{pause:500ms}} world."})
    calls = 0

    def factory(_env, _model):
        def provider(_request):
            nonlocal calls
            calls += 1
            if calls == 2:
                if isinstance(second_chunk, Exception):
                    raise second_chunk
                return second_chunk
            return ProviderAudio("audio/wav", _nonzero_wav(240))

        return provider

    out_dir = tmp_path / "out"
    err = io.StringIO()
    code = run_synth(
        plan_path=plan_path,
        stdin=Stdin(tty=True),
        process_env=OPENROUTER_ENV,
        dotenv_path=tmp_path / "missing.env",
        out_dir=out_dir,
        voice="voice-1",
        model=OPENROUTER_UNMAPPED,
        instruction=None,
        provider_factory=factory,
        stderr=err,
        progress_mode="json",
    )
    assert code == 1
    assert calls == 2  # positive control: chunk 1 succeeded and chunk 2 was reached
    assert not (out_dir / "audio" / "001.wav").exists()
    assert json.loads((out_dir / "synth_record.json").read_text(encoding="utf-8")) == {"scenes": []}
    events = [json.loads(line) for line in err.getvalue().splitlines()]
    fail_event = events[-1]
    assert fail_event["event"] == "fail"
    assert fail_event["kind"] == expected_kind
    assert fail_event["status"] == expected_status
    assert fail_event["scene"] == 1
