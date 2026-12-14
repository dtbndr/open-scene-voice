"""run_synth with a local provider (Local HTTP): keyless, ready-before-write, record shape, scene settings, body cap, close teardown."""

import json

import pytest
from run_synth_helper import AUDIO, Recorder, run, wavs

from scenevoice.synth.provider import ProviderError

MODEL = "local-http"
VOICE_A = "alloy"
VOICE_B = "nova"
BASE_ENV = {
    "SCENEVOICE_LOCAL_HTTP_URL": "http://127.0.0.1:8880",
    "SCENEVOICE_LOCAL_HTTP_MODEL": "kokoro",
}
NOT_READY = "SCENEVOICE_LOCAL_HTTP_URL is not set"
SENTINEL = "sk-or-SENTINEL-must-never-be-read"


def local_run(tmp_path, rec, **kw):
    env = dict(kw.pop("env", BASE_ENV))
    env.setdefault("SCENEVOICE_TOOLS_FILE", str(tmp_path / "tools.env"))
    args = dict(env=env, model=MODEL, voice=VOICE_A)
    args.update(kw)
    return run(tmp_path, rec, **args)


def test_not_installed_local_provider_writes_no_files(tmp_path):
    # P1: an unready local provider stops the run before DIR/audio or an empty synth_record.json is created.
    rec = Recorder()
    code, err = local_run(tmp_path, rec, env={"HOME": str(tmp_path), "XDG_CONFIG_HOME": str(tmp_path / "xdg")})
    assert code == 1 and NOT_READY in err
    assert rec.models == [] and not (tmp_path / "out").exists()


def test_keyless_run_reads_no_env_or_key_file_and_hands_the_factory_only_safe_vars(tmp_path):
    # Key-leak criterion: a keyless local synth never opens .env or the key file, even a broken one,
    # and the factory receives only safe runtime paths and tool settings (never keys).
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"OPENROUTER_API_KEY={SENTINEL}\nVERTEX_AUTHORIZATION_KEY={SENTINEL}\n")
    keys = tmp_path / "keys.env"
    keys.write_text("this is not a key file\x00\xff")
    rec = Recorder()
    xdg = tmp_path / "xdg"
    code, err = local_run(
        tmp_path, rec,
        env={
            **BASE_ENV,
            "XDG_CONFIG_HOME": str(xdg),
            "HOME": str(tmp_path),
            "OPENROUTER_API_KEY": SENTINEL,
        },
        dotenv_path=dotenv, key_file_path=keys,
    )  # fmt: skip
    assert code == 0, err
    assert SENTINEL not in err and len(rec.envs) == 1
    assert SENTINEL not in rec.envs[0].values() and "OPENROUTER_API_KEY" not in rec.envs[0]
    assert set(rec.envs[0]) == {
        "XDG_CONFIG_HOME",
        "HOME",
        "SCENEVOICE_TOOLS_FILE",
        "SCENEVOICE_LOCAL_HTTP_URL",
        "SCENEVOICE_LOCAL_HTTP_MODEL",
    }


def test_p1_keyless_factory_env_forwards_canonical_windows_runtime_vars_and_no_keys(tmp_path):
    # P1 + key-leak criterion: Windows runtime essentials are matched case-insensitively and
    # normalized to canonical uppercase keys; provider keys in any case are never forwarded.
    rec = Recorder()
    win_env = {
        **BASE_ENV,
        "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"),
        "Path": r"C:\Windows\System32",
        "SystemRoot": r"C:\Windows",
        "windir": r"C:\Windows",
        "ComSpec": r"C:\Windows\System32\cmd.exe",
        "pathext": ".COM;.EXE;.BAT;.CMD",
        "UserProfile": str(tmp_path),
        "LocalAppData": str(tmp_path / "local"),
        "AppData": str(tmp_path / "roaming"),
        "temp": str(tmp_path / "temp"),
        "tmp": str(tmp_path / "tmp"),
        "openrouter_api_key": SENTINEL,
    }
    code, err = local_run(tmp_path, rec, env=win_env)
    assert code == 0, err
    seen = rec.envs[0]
    expected_keys = {
        "PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
        "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP",
        "SCENEVOICE_TOOLS_FILE", "SCENEVOICE_LOCAL_HTTP_URL", "SCENEVOICE_LOCAL_HTTP_MODEL",
    }
    assert set(seen) == expected_keys
    assert seen["APPDATA"] == str(tmp_path / "roaming")
    assert SENTINEL not in seen.values()


def test_record_entry_has_null_instruction_and_alignment(tmp_path):
    # P1: the local record entry shape; the audio is the provider's WAV, one file per scene.
    rec = Recorder(provider=lambda n: AUDIO)
    code, err = local_run(tmp_path, rec)
    assert code == 0, err
    scenes = json.loads((tmp_path / "out" / "synth_record.json").read_text())["scenes"]
    assert [(e["voice"], e["model"], e["instruction"], e["alignment"]) for e in scenes] == [
        (VOICE_A, MODEL, None, None)
    ] * 3
    assert all("language" not in e for e in scenes)
    assert wavs(tmp_path) == ["001.wav", "002.wav", "003.wav"]


def test_scene_mode_refuses_other_settings_and_accepts_the_recorded_ones(tmp_path):
    # P1: wrong settings must not silently regenerate; the recorded voice/model pass through the existing check.
    assert local_run(tmp_path, Recorder())[0] == 0
    refused = Recorder()
    code, err = local_run(tmp_path, refused, voice=VOICE_B, scene=2)
    assert code == 1 and refused.models == [] and VOICE_A in err and VOICE_B in err
    accepted = Recorder()
    code, err = local_run(tmp_path, accepted, scene=2)
    assert code == 0, err
    assert [c.voice for c in accepted.calls] == [VOICE_A]


@pytest.mark.parametrize(("size", "expected"), [(2500, 0), (2501, 1)])
def test_body_cap_boundary_through_run_synth(tmp_path, size, expected):
    # P1: a scene at 2500 characters runs; one character over names the offender and writes nothing.
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps({"scenes": [{"ordinal": 1, "title": "t", "body": "x" * size}]}))
    code, err = local_run(tmp_path, Recorder(), plan=plan)
    assert code == expected
    if expected:
        assert "body over 2500 characters: scene 1: 2501 characters" in err
        assert not (tmp_path / "out").exists()


@pytest.mark.parametrize(
    ("outcome", "expected_code"),
    [
        pytest.param("ok", 0, id="success"),
        pytest.param("error", 1, id="provider-error"),
        pytest.param("interrupt", 1, id="keyboard-interrupt"),
    ],
)
def test_p0_closeable_provider_close_runs_in_finally(tmp_path, outcome, expected_code):
    # P0 (resource teardown): run_synth always calls provider.close() in finally on success, error, or stop.
    closed = []

    class CloseableProvider:
        def __call__(self, request):
            if outcome == "error":
                raise ProviderError("boom")
            if outcome == "interrupt":
                raise KeyboardInterrupt
            return AUDIO

        def close(self):
            closed.append(True)

    class CloseableFactory:
        def factory(self, env, model, **kw):
            return CloseableProvider()

    code, err = local_run(tmp_path, CloseableFactory())
    assert code == expected_code, err
    assert closed == [True]
