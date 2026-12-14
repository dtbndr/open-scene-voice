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
    local_http_entry,
    write_record,
)

from scenevoice.align import split_sentences
from scenevoice.align.local_aligner import AlignerUnavailable
from scenevoice.align.run_align import run_align
from scenevoice.align.scene_timings import SceneTimings
from scenevoice.pack import LineTiming
from scenevoice.tools.settings import LOCAL_HTTP_ASR_URL

PREFIX = "scenevoice align: "
MISSING = "the local aligner is not installed"
LOCAL_HTTP_NOT_READY = f"This pack uses Local HTTP, so line markers are found on your computer, and {MISSING}"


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


def local_pack(tmp_path, bodies=BODIES, entries=None):
    plan, out, wavs = pack_dir(tmp_path, bodies)
    made = entries(wavs) if entries else [local_http_entry(n, w) for n, w in enumerate(wavs, 1)]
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


def test_local_pack_aligns_locally_without_flag_key_or_env_read(tmp_path, poisoned_env):
    # rules: paid call without confirm (never OpenRouter) and key-leak criterion (no key, .env or
    # key-file read), even with a broken keys.env and an unreadable .env
    plan, out = local_pack(tmp_path)
    (tmp_path / ".env").mkdir()
    (tmp_path / "keys.env").write_bytes(b"\xff\xfe broken")
    local = LocalFake()
    code, err, built = go(tmp_path, plan, out, local)
    lines = err.splitlines()
    assert code == 0 and local.seen == [1, 2] and len(built) == 1
    assert lines[-1] == PREFIX + "OK 2 scenes, 4 lines, 0 unmatched, 0 from synth record, 2 aligned locally"
    assert "transcribed" not in err and (out / "line_timings.json").exists()


@pytest.mark.parametrize("aligner", [None, "local-http"])
def test_default_local_aligner_fails_with_unconfigured_asr_hint_without_keys_or_openrouter(
    tmp_path, poisoned_env, aligner
):
    # security criterion: paid call without confirm + key leak; unconfigured local-http ASR fails with
    # actionable setup hint without reading keys or calling OpenRouter; _LOCAL_VOICE_NOT_READY wraps only implicit aligner=None.
    plan, out = local_pack(tmp_path)
    err = io.StringIO()
    process_env = {
        "OPENROUTER_API_KEY": KEY,
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
    }
    code = run_align(
        plan, NoTerminal(), process_env, tmp_path / ".env", out, poisoned_transcriber, err,
        key_file_path=tmp_path / "keys.env", progress_mode="json", aligner=aligner, local_aligner_factory=None,
    )
    events = [json.loads(x) for x in err.getvalue().splitlines()]
    assert code == 1 and len(events) == 1
    assert events[0]["kind"] == "other"
    if aligner is None:
        assert events[0]["message"].startswith(
            "This pack uses Local HTTP, so line markers are found on your computer, and "
        )
    else:
        assert not events[0]["message"].startswith("This pack uses ")
    assert LOCAL_HTTP_ASR_URL in events[0]["message"]
    assert "scenevoice tools set" in events[0]["message"]
    assert not (out / "line_timings.json").exists()


def test_default_local_aligner_wires_make_local_http_aligner_without_keys_or_openrouter(
    tmp_path, poisoned_env, monkeypatch
):
    # P0 + security (key leak, paid call without confirm): default local_aligner_factory=None invokes
    # make_local_http_aligner without touching resolve_env or OpenRouter.
    plan, out = local_pack(tmp_path)
    responses = iter([body(SCENE1), body(SCENE2_FULL)])
    monkeypatch.setattr(
        "scenevoice.align.local_aligner.transcribe_local_http",
        lambda base_url, model, wav: next(responses),
    )
    err = io.StringIO()
    process_env = {
        "OPENROUTER_API_KEY": KEY,
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        LOCAL_HTTP_ASR_URL: "http://127.0.0.1:8123",
    }
    code = run_align(
        plan, NoTerminal(), process_env, tmp_path / ".env", out, poisoned_transcriber, err,
        key_file_path=tmp_path / "keys.env", progress_mode="text", aligner=None, local_aligner_factory=None,
    )
    assert code == 0, err.getvalue()
    assert err.getvalue().splitlines()[-1].endswith("0 from synth record, 2 aligned locally")
    assert (out / "line_timings.json").exists()


@pytest.mark.parametrize(
    ("aligner", "expected_message"),
    [(None, LOCAL_HTTP_NOT_READY), ("local", MISSING), ("local-http", MISSING)],
)
def test_local_pack_with_aligner_missing_fails_with_fetch_hint_paid_call_without_confirm(
    tmp_path, poisoned_env, aligner, expected_message
):
    # security criterion: paid call without confirm; never a fallback to hosted OpenRouter;
    # _LOCAL_VOICE_NOT_READY wraps only implicit aligner=None.
    plan, out = local_pack(tmp_path)
    code, err, _ = go(tmp_path, plan, out, AlignerUnavailable(MISSING), aligner=aligner, json_mode=True)
    events = [json.loads(x) for x in err.splitlines()]
    assert code == 1 and len(events) == 1
    assert events[0]["kind"] == "other" and events[0]["message"] == expected_message
    assert not (out / "line_timings.json").exists()


def test_explicit_openrouter_flag_sends_local_voice_scenes_to_the_hosted_transcriber(tmp_path):
    # security criterion: paid call only on an explicit flag; the flag is honoured for a local voice
    plan, out = local_pack(tmp_path)
    local = LocalFake()
    fake = Fake([body(SCENE1), body(SCENE2_FULL)])
    code, err, built = go(
        tmp_path, plan, out, local, aligner="openrouter", factory=lambda key: fake, env={"OPENROUTER_API_KEY": KEY}
    )
    assert code == 0 and len(fake.received) == 2 and local.seen == [] and built == []
    assert "NOTE" not in err and "does not apply" not in err
    assert err.splitlines()[-1].endswith("0 from synth record, 2 transcribed")
    assert (out / "line_timings.json").exists()


def test_local_scene_with_sha_mismatch_asks_to_rerun_synth(tmp_path):
    # P1/P0 by output: a wrong marker corrupts delivered output
    plan, out = local_pack(
        tmp_path, entries=lambda w: [local_http_entry(1, w[0]), local_http_entry(2, w[1], sha256="0" * 64)]
    )
    code, err, built = go(tmp_path, plan, out, LocalFake())
    assert code == 1 and built == []
    assert err.strip() == PREFIX + "FAIL synth_record.json sha256 differs from the WAV for scene 2, re-run synth --scene 2"


@pytest.mark.parametrize(
    "model, expected",
    [("local-http", True), ("eleven_flash_v2_5", False), ("gemini-3.8-flash-tts", False), ("piper", False), ("hf-tts", False), ("nope", False)],
)
def test_routes_local_predicate_is_the_provider_capability_paid_call_without_confirm(model, expected):
    # the one shared predicate (align route_record and web listen_scenes): only a local-alignment provider
    from scenevoice.synth import routes_local

    assert routes_local(model) is expected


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
