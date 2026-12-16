"""Tool settings: where they are read from and which values are accepted."""

import pytest

from scenevoice.tools.settings import (
    LOCAL_HTTP_ASR_MODEL,
    LOCAL_HTTP_ASR_URL,
    LOCAL_HTTP_DESIGN_MODEL,
    LOCAL_HTTP_DESIGN_URL,
    LOCAL_HTTP_MODEL,
    LOCAL_HTTP_URL,
    LOCAL_TTS_MODEL,
    SETTING_NAMES,
    resolve_setting,
    set_setting,
    tools_file_path,
)


def test_p1_the_environment_wins_over_the_tools_file_and_dot_env_is_never_read(tmp_path, monkeypatch):
    # P1: a local run uses the server URL the user named.
    monkeypatch.chdir(tmp_path)
    from_dotenv = "http://127.0.0.1:7001"
    from_file = "http://127.0.0.1:7002"
    from_env = "http://127.0.0.1:7003"
    (tmp_path / ".env").write_text(f"{LOCAL_HTTP_URL}={from_dotenv}\n")
    xdg = {
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "APPDATA": str(tmp_path / "config"),
        "SCENEVOICE_KEYS_FILE": str(tmp_path / "elsewhere" / "keys.env"),
    }
    path = tools_file_path(xdg)
    assert path == tmp_path / "config" / "scenevoice" / "tools.env"
    assert resolve_setting(LOCAL_HTTP_URL, xdg).value is None
    path.parent.mkdir(parents=True)
    path.write_text(f"{LOCAL_HTTP_URL}='{from_file}'\n")
    assert resolve_setting(LOCAL_HTTP_URL, xdg).value == from_file
    assert resolve_setting(LOCAL_HTTP_URL, {**xdg, LOCAL_HTTP_URL: from_env}).value == from_env


def test_p1_setting_names_include_tts_asr_and_design():
    # P1: SETTING_NAMES exposes starter custom model plus TTS, ASR, and VoiceDesign local-http settings in canonical order.
    assert SETTING_NAMES == (
        LOCAL_TTS_MODEL,
        LOCAL_HTTP_URL,
        LOCAL_HTTP_MODEL,
        LOCAL_HTTP_ASR_URL,
        LOCAL_HTTP_ASR_MODEL,
        LOCAL_HTTP_DESIGN_URL,
        LOCAL_HTTP_DESIGN_MODEL,
    )


@pytest.mark.parametrize(
    ("name", "value", "accepted"),
    [
        # P1: starter custom model directory/pack setting accepts printable non-blank text, rejects blank/control chars
        (LOCAL_TTS_MODEL, "/models/my-voice", True),
        (LOCAL_TTS_MODEL, "bad\nmodel", False),
        # security (loopback perimeter): URL must be loopback http://, never an absolute path or remote host
        (LOCAL_HTTP_URL, "http://127.0.0.1:8000", True),
        (LOCAL_HTTP_URL, "/etc/passwd", False),
        (LOCAL_HTTP_MODEL, "tts-1", True),
        (LOCAL_HTTP_MODEL, "bad\nmodel", False),
        (LOCAL_HTTP_ASR_URL, "http://127.0.0.1:8001", True),
        (LOCAL_HTTP_ASR_URL, "https://example.com", False),
        (LOCAL_HTTP_ASR_MODEL, "whisper-1", True),
        (LOCAL_HTTP_ASR_MODEL, "bad\nmodel", False),
        # security (loopback perimeter): VoiceDesign URL must be loopback http:// without userinfo/query/fragment
        (LOCAL_HTTP_DESIGN_URL, "http://127.0.0.1:8002", True),
        (LOCAL_HTTP_DESIGN_URL, "https://example.com", False),
        (LOCAL_HTTP_DESIGN_URL, "http://user:pass@127.0.0.1:8002", False),
        (LOCAL_HTTP_DESIGN_URL, "http://127.0.0.1:8002?q=1#frag", False),
        (LOCAL_HTTP_DESIGN_MODEL, "Qwen3-TTS-VoiceDesign", True),
        (LOCAL_HTTP_DESIGN_MODEL, "bad\nmodel", False),
    ],
)
def test_p1_a_setting_value_is_checked(tmp_path, name, value, accepted):
    # P1: invalid values are rejected by the shared check; URL errors name the specific setting.
    environ = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env"), name: value}
    setting = resolve_setting(name, environ)
    assert (setting.value, setting.problem is None) == ((value, True) if accepted else (None, False))
    if not accepted:
        assert setting.problem is not None
        assert name in setting.problem
        assert "unknown tool setting" not in setting.problem


def test_p1_a_value_from_the_tools_file_gets_the_same_check(tmp_path):
    # P1: wiring for the second source.
    (tmp_path / "tools.env").write_text(f"{LOCAL_HTTP_URL}='https://example.com'\n")
    setting = resolve_setting(LOCAL_HTTP_URL, {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    assert setting.value is None and setting.problem is not None


def test_p1_set_setting_saves_local_http_url_and_model(tmp_path):
    # P1: tools.env accepts SCENEVOICE_LOCAL_HTTP_URL and SCENEVOICE_LOCAL_HTTP_MODEL.
    path = tmp_path / "tools.env"
    assert set_setting(path, LOCAL_HTTP_URL, "http://127.0.0.1:8000") is None
    assert set_setting(path, LOCAL_HTTP_MODEL, "tts-1") is None
    env = {"SCENEVOICE_TOOLS_FILE": str(path)}
    assert resolve_setting(LOCAL_HTTP_URL, env).value == "http://127.0.0.1:8000"
    assert resolve_setting(LOCAL_HTTP_MODEL, env).value == "tts-1"
