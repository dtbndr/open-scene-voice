"""`align` routing without a paid call: local-provider scenes and mismatched ElevenLabs scenes."""

import hashlib
import io
import json
import sys

import pytest
from align_run_helper import (
    BODIES,
    KEY,
    SCENE1,
    SCENE2_FULL,
    Fake,
    NoTerminal,
    body,
    pack_dir,
)
from record_helper import (
    eleven_entry,
    gemini_entry,
    kokoro_entry,
    piper_entry,
    qwen_entry,
    write_record,
)

from scenevoice.align import split_sentences
from scenevoice.align.run_align import run_align
from scenevoice.align.scene_timings import SceneTimings
from scenevoice.align.whisper_line_timer import AlignerUnavailable
from scenevoice.pack import LineTiming

PREFIX = "scenevoice align: "
MISSING = "`whisper-cli` was not found on PATH"
NOT_READY = f"This pack uses Kokoro, so line markers are found on your computer, and {MISSING}"


class LocalFake:
    def __init__(self):
        self.seen = []

    def __call__(self, scene, wav):
        self.seen.append(scene.ordinal)
        lines = [LineTiming(t, 100 * i) for i, t in enumerate(split_sentences(scene.body))]
        return SceneTimings(scene.ordinal, hashlib.sha256(wav.data).hexdigest(), lines)


def poisoned_transcriber(key):
    raise AssertionError("paid call without confirm: the OpenRouter factory was touched")


@pytest.fixture
def poisoned_env(monkeypatch):
    module = sys.modules["scenevoice.align.run_align"]
    assert hasattr(module, "resolve_env")  # positive control: the patch target exists

    def no_resolve(*a, **k):
        raise AssertionError("key-leak criterion: resolve_env was called")

    monkeypatch.setattr(module, "resolve_env", no_resolve)


def kokoro_pack(tmp_path, bodies=BODIES, entries=None):
    plan, out, wavs = pack_dir(tmp_path, bodies)
    made = entries(wavs) if entries else [kokoro_entry(n, w) for n, w in enumerate(wavs, 1)]
    write_record(out, *made)
    return plan, out


def go(tmp_path, plan, out, local, *, aligner=None, factory=poisoned_transcriber, env=None, json_mode=False):
    err = io.StringIO()
    built = []

    def local_factory(environ, directory):
        built.append(environ)
        if isinstance(local, Exception):
            raise local
        return local

    code = run_align(
        plan, NoTerminal(), {} if env is None else env, tmp_path / ".env", out, factory, err,
        key_file_path=tmp_path / "keys.env", progress_mode="json" if json_mode else "text",
        aligner=aligner, local_aligner_factory=local_factory,
    )
    return code, err.getvalue(), built


def test_kokoro_pack_aligns_locally_without_flag_key_or_env_read(tmp_path, poisoned_env):
    # rules: paid call without confirm (never OpenRouter) and key-leak criterion (no key, .env or
    # key-file read), even with a broken keys.env and an unreadable .env
    plan, out = kokoro_pack(tmp_path)
    (tmp_path / ".env").mkdir()
    (tmp_path / "keys.env").write_bytes(b"\xff\xfe broken")
    local = LocalFake()
    code, err, built = go(tmp_path, plan, out, local)
    lines = err.splitlines()
    assert code == 0 and local.seen == [1, 2] and len(built) == 1
    assert lines[-1] == PREFIX + "OK 2 scenes, 4 lines, 0 unmatched, 0 from synth record, 2 aligned locally"
    assert "transcribed" not in err and (out / "line_timings.json").exists()


@pytest.mark.parametrize("aligner", [None, "local"])
def test_kokoro_pack_with_aligner_missing_fails_with_fetch_hint_paid_call_without_confirm(
    tmp_path, poisoned_env, aligner
):
    # security criterion: paid call without confirm; never a fallback to hosted OpenRouter
    plan, out = kokoro_pack(tmp_path)
    code, err, _ = go(tmp_path, plan, out, AlignerUnavailable(MISSING), aligner=aligner, json_mode=True)
    events = [json.loads(x) for x in err.splitlines()]
    assert code == 1 and len(events) == 1
    assert events[0]["kind"] == "other" and events[0]["message"] == NOT_READY
    assert not (out / "line_timings.json").exists()


def test_explicit_openrouter_flag_sends_local_voice_scenes_to_the_hosted_transcriber(tmp_path):
    # security criterion: paid call only on an explicit flag; the flag is honoured for a local voice
    plan, out = kokoro_pack(tmp_path)
    local = LocalFake()
    fake = Fake([body(SCENE1), body(SCENE2_FULL)])
    code, err, built = go(
        tmp_path, plan, out, local, aligner="openrouter", factory=lambda key: fake, env={"OPENROUTER_API_KEY": KEY}
    )
    assert code == 0 and len(fake.received) == 2 and local.seen == [] and built == []
    assert "NOTE" not in err and "does not apply" not in err
    assert err.splitlines()[-1].endswith("0 from synth record, 2 transcribed")
    assert (out / "line_timings.json").exists()


def test_kokoro_scene_with_sha_mismatch_asks_to_rerun_synth(tmp_path):
    # P1/P0 by output: a wrong marker corrupts delivered output
    plan, out = kokoro_pack(
        tmp_path, entries=lambda w: [kokoro_entry(1, w[0]), kokoro_entry(2, w[1], sha256="0" * 64)]
    )
    code, err, built = go(tmp_path, plan, out, LocalFake())
    assert code == 1 and built == []
    assert err.strip() == PREFIX + "FAIL synth_record.json sha256 differs from the WAV for scene 2, re-run synth --scene 2"


def test_kokoro_scene_aligns_locally_while_gemini_scene_is_transcribed(tmp_path):
    # rule: per-scene routing in a mixed pack (unsupported but defined); default --aligner openrouter
    plan, out = kokoro_pack(
        tmp_path, entries=lambda w: [kokoro_entry(1, w[0]), gemini_entry(2, w[1])]
    )
    local = LocalFake()
    words = [(" Keep", 0.1), (" it", 0.2), (" simple.", 0.3), (" See", 1.0), (" you", 1.1), (" next", 1.2), (" time.", 1.3)]
    body = json.dumps(
        {"text": "x", "words": [{"word": w, "start": s, "end": s + 0.1} for w, s in words]}
    ).encode()
    fake = Fake([body])
    code, err, _ = go(tmp_path, plan, out, local, factory=lambda key: fake, env={"OPENROUTER_API_KEY": KEY})
    assert code == 0 and local.seen == [1] and len(fake.received) == 1
    assert err.splitlines()[-1].endswith("0 from synth record, 1 aligned locally, 1 transcribed")


@pytest.mark.parametrize(
    "model, expected",
    [("kokoro", True), ("eleven_flash_v2_5", False), ("gemini-3.8-flash-tts", False), ("nope", False)],
)
def test_routes_local_predicate_is_the_provider_capability_paid_call_without_confirm(model, expected):
    # the one shared predicate (align route_record and web listen_scenes): only a local-alignment provider
    from scenevoice.synth import routes_local

    assert routes_local(model) is expected


PIPER_NOT_READY = NOT_READY.replace("Kokoro", "Piper")


def piper_pack(tmp_path):
    plan, out, wavs = pack_dir(tmp_path, BODIES)
    write_record(out, *[piper_entry(n, w) for n, w in enumerate(wavs, 1)])
    return plan, out


def test_piper_pack_aligns_locally_and_names_piper_in_the_aligner_not_ready_text(tmp_path, poisoned_env):
    # security criterion: paid call without confirm (a Piper scene never reaches OpenRouter without the flag);
    # P1: the first sentence a user sees names their provider
    plan, out = piper_pack(tmp_path)
    local = LocalFake()
    code, err, _ = go(tmp_path, plan, out, local)
    assert code == 0 and local.seen == [1, 2] and "transcribed" not in err
    code, err, _ = go(tmp_path, plan, out, AlignerUnavailable(MISSING), json_mode=True)
    events = [json.loads(x) for x in err.splitlines()]
    assert code == 1 and len(events) == 1 and events[0]["message"] == PIPER_NOT_READY


QWEN_NOT_READY = NOT_READY.replace("Kokoro", "Qwen")


def test_qwen_pack_aligns_locally_and_never_reaches_the_openrouter_transcriber(tmp_path, poisoned_env):
    # security criterion: paid call without confirm (a Qwen scene never reaches transcriber_factory without the flag);
    # P1: the aligner-not-ready sentence names Qwen
    plan, out, wavs = pack_dir(tmp_path, BODIES)
    write_record(out, *[qwen_entry(n, w) for n, w in enumerate(wavs, 1)])
    local = LocalFake()
    code, err, _ = go(tmp_path, plan, out, local)
    assert code == 0 and local.seen == [1, 2] and "transcribed" not in err
    code, err, _ = go(tmp_path, plan, out, AlignerUnavailable(MISSING), json_mode=True)
    events = [json.loads(x) for x in err.splitlines()]
    assert code == 1 and len(events) == 1 and events[0]["message"] == QWEN_NOT_READY


def test_paid_call_without_confirm_mismatched_elevenlabs_scene_stops_without_flag(tmp_path, poisoned_env):
    # rule: paid call without confirm (P0, named security criterion): a mismatched ElevenLabs scene stops
    # before any key, .env or key-file read, transcriber or local aligner, and writes nothing
    plan, out, wavs = pack_dir(tmp_path, [*BODIES, "One more thing. Bye."])
    write_record(
        out,
        eleven_entry(1, wavs[0], BODIES[0]),
        eleven_entry(2, wavs[1], "edited since voicing"),
        eleven_entry(3, wavs[2], "also edited since voicing"),
    )
    (tmp_path / ".env").mkdir()
    (tmp_path / "keys.env").write_bytes(b"\xff\xfe broken")
    untouched = AssertionError("paid call without confirm: the local aligner factory was touched")
    code, err, built = go(tmp_path, plan, out, untouched, json_mode=True)
    (event,) = [json.loads(line) for line in err.splitlines()]
    assert code == 1 and built == [] and not (out / "line_timings.json").exists()
    assert (event["kind"], event["message"]) == (
        "invalid_input",
        "synth_record.json alignment text differs from plan body for scene 2, re-run synth --scene 2, "
        "or run align with --aligner local to time the existing audio at no cost",
    )
