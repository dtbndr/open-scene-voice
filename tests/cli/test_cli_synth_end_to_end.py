import json
import sys
import wave

import pytest
from common_helper import Stdin
from paths_helper import REPO_ROOT
from wav_helper import make_wav

from scenevoice.align import ALIGN_ENV_NAMES
from scenevoice.cli.main import main
from scenevoice.plan import serialize_plan
from scenevoice.synth import (
    ELEVENLABS_ENV_NAMES,
    Alignment,
    ProviderAudio,
)
from scenevoice.validation import load_scenes

ROOT = REPO_ROOT
FRAMES = 5
AUDIO = ProviderAudio("audio/wav", make_wav(FRAMES), Alignment(("a",), (0.0,), (0.1,)))


class Fake:
    def __init__(self):
        self.factory_calls = 0
        self.calls = []

    def factory(self, env, model):
        self.factory_calls += 1

        def provider(request):
            body = request.body
            voice = request.voice
            style = request.instruction
            self.calls.append((body, voice, style))
            return AUDIO

        return provider


def plan_bytes(name):
    result = load_scenes((ROOT / name).read_bytes())
    return serialize_plan(result).encode("utf-8")


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ELEVENLABS_ENV_NAMES:
        monkeypatch.setenv(name, "dummy-value")
    return tmp_path


@pytest.mark.parametrize(
    "script", ["sample/scripts/short.md", "sample/scripts/long.md"]
)
@pytest.mark.parametrize("via", ["file", "stdin"])
def test_writes_one_valid_wav_per_scene(env, capsys, monkeypatch, script, via):
    data = plan_bytes(script)
    scene_count = len(json.loads(data)["scenes"])
    out = env / "out"
    args = [
        "synth",
        "--out",
        str(out),
        "--voice",
        "voice-id",
        "--model",
        "eleven_flash_v2_5",
    ]
    if via == "file":
        plan = env / "plan.json"
        plan.write_bytes(data)
        args.insert(1, str(plan))
    else:
        monkeypatch.setattr("sys.stdin", Stdin(data))
    fake = Fake()
    code = main(args, provider_factory=fake.factory)
    captured = capsys.readouterr()
    assert code == 0
    assert captured.out == ""
    assert captured.err.splitlines()[-1].startswith("scenevoice synth: OK")
    wavs = sorted((out / "audio").glob("*.wav"))
    assert scene_count >= 1
    assert len(wavs) == scene_count == len(fake.calls)
    assert len(list((out / "audio").iterdir())) == scene_count
    assert sorted(p.name for p in out.iterdir()) == ["audio", "synth_record.json"]
    for path in wavs:
        with wave.open(str(path), "rb") as w:
            assert (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (
                24000,
                1,
                2,
            )
            assert w.getnframes() == FRAMES


def test_rerun_into_same_directory_is_refused(env, capsys):
    plan = env / "plan.json"
    plan.write_bytes(plan_bytes("sample/scripts/short.md"))
    args = [
        "synth",
        str(plan),
        "--out",
        str(env / "out"),
        "--voice",
        "voice-id",
        "--model",
        "eleven_flash_v2_5",
    ]
    assert main(args, provider_factory=Fake().factory) == 0
    capsys.readouterr()
    again = Fake()
    assert main(args, provider_factory=again.factory) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.splitlines()[-1].startswith("scenevoice synth: FAIL")
    assert again.calls == []


def test_missing_env_fails_without_directory_or_real_factory(
    tmp_path, capsys, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    for name in ELEVENLABS_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("sys.stdin", Stdin(plan_bytes("sample/scripts/short.md")))
    called = []
    monkeypatch.setattr(
        sys.modules["scenevoice.cli.main"],
        "make_provider",
        lambda env, model: called.append(env),
    )
    out = tmp_path / "out"
    code = main(
        [
            "synth",
            "--out",
            str(out),
            "--voice",
            "voice-id",
            "--model",
            "eleven_flash_v2_5",
        ]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert captured.out == ""
    lines = [ln for ln in captured.err.splitlines() if ln]
    assert len(lines) == 1 and lines[0].startswith("scenevoice synth: FAIL")
    positions = [lines[0].index(name) for name in ELEVENLABS_ENV_NAMES]
    assert positions == sorted(positions)
    assert not out.exists()
    assert called == []


def test_env_example_matches_env_names():
    # P1: every name the commands read is documented in .env.example, and nothing else is.
    # Order and sample values are the owner's to choose.
    from scenevoice.synth.env_names import DEEPGRAM_ENV_NAMES
    from scenevoice.tools.settings import SETTING_NAMES

    lines = (ROOT / ".env.example").read_text().splitlines()
    names = [ln.split("=", 1)[0] for ln in lines if ln and not ln.startswith("#")]
    used = {*ELEVENLABS_ENV_NAMES, *DEEPGRAM_ENV_NAMES, *ALIGN_ENV_NAMES, *SETTING_NAMES}
    assert len(names) == len(set(names))
    assert set(names) == used


def test_scene_regenerates_only_that_scene(env, capsys):
    plan = env / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "scenes": [
                    {"ordinal": 1, "title": "a", "body": "body one"},
                    {"ordinal": 2, "title": "b", "body": "body two"},
                ]
            }
        )
    )
    out = env / "out"
    base = [
        "synth",
        str(plan),
        "--out",
        str(out),
        "--voice",
        "voice-id",
        "--model",
        "eleven_flash_v2_5",
    ]
    assert main(base, provider_factory=Fake().factory) == 0
    first = (out / "audio" / "001.wav").read_bytes()
    capsys.readouterr()
    again = Fake()
    assert main([*base, "--scene", "2"], provider_factory=again.factory) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert [c[0] for c in again.calls] == ["body two"]
    assert (out / "audio" / "001.wav").read_bytes() == first
    assert sorted(p.name for p in (out / "audio").iterdir()) == ["001.wav", "002.wav"]
    assert sorted(p.name for p in out.iterdir()) == ["audio", "synth_record.json"]
    with wave.open(str(out / "audio" / "002.wav"), "rb") as w:
        assert w.getnframes() == FRAMES
