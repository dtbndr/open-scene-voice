"""Tool settings: where they are read from and which values are accepted."""

import os
from pathlib import PureWindowsPath

import pytest

import scenevoice.tools.settings as settings_mod
from scenevoice.tools.settings import (
    resolve_setting,
    set_setting,
    setting_problem,
    tools_file_path,
)

WHISPER = "SCENEVOICE_WHISPER_MODEL"
HF_TTS = "SCENEVOICE_HF_TTS_MODEL"


def test_p1_the_environment_wins_over_the_tools_file_and_dot_env_is_never_read(tmp_path, monkeypatch):
    # P1: a local run uses the model the user named.
    monkeypatch.chdir(tmp_path)
    from_dotenv = str(tmp_path / "from-dot-env")
    from_file = str(tmp_path / "from-file")
    from_env = str(tmp_path / "from-env")
    (tmp_path / ".env").write_text(f"{WHISPER}={from_dotenv}\n")
    xdg = {
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "APPDATA": str(tmp_path / "config"),
        "SCENEVOICE_KEYS_FILE": str(tmp_path / "elsewhere" / "keys.env"),
    }
    path = tools_file_path(xdg)
    assert path == tmp_path / "config" / "scenevoice" / "tools.env"
    assert resolve_setting(WHISPER, xdg).value is None
    path.parent.mkdir(parents=True)
    path.write_text(f"{WHISPER}='{from_file}'\n")
    assert resolve_setting(WHISPER, xdg).value == from_file
    assert resolve_setting(WHISPER, {**xdg, WHISPER: from_env}).value == from_env


@pytest.mark.parametrize(
    ("name", "value", "accepted"),
    [
        (WHISPER, os.path.abspath("/models/ggml.bin"), True),
        (WHISPER, "models/ggml.bin", False),
        # security (loopback perimeter): URL must be loopback http://, never an absolute path like /etc/passwd
        ("SCENEVOICE_LOCAL_HTTP_URL", "http://127.0.0.1:8000", True),
        ("SCENEVOICE_LOCAL_HTTP_URL", "/etc/passwd", False),
        ("SCENEVOICE_LOCAL_HTTP_MODEL", "tts-1", True),
        ("SCENEVOICE_LOCAL_HTTP_MODEL", "bad\nmodel", False),
    ],
)
def test_p1_a_setting_value_is_checked(name, value, accepted):
    # P1: a relative path would resolve inside the run folder in the project.
    setting = resolve_setting(name, {name: value})
    assert (setting.value, setting.problem is None) == ((value, True) if accepted else (None, False))


def test_p1_a_value_from_the_tools_file_gets_the_same_check(tmp_path):
    # P1: wiring for the second source.
    (tmp_path / "tools.env").write_text(f"{WHISPER}='models/ggml.bin'\n")
    setting = resolve_setting(WHISPER, {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    assert setting.value is None and setting.problem is not None


def test_p1_set_setting_saves_local_http_url_and_model(tmp_path):
    # P1: tools.env accepts SCENEVOICE_LOCAL_HTTP_URL and SCENEVOICE_LOCAL_HTTP_MODEL.
    path = tmp_path / "tools.env"
    assert set_setting(path, "SCENEVOICE_LOCAL_HTTP_URL", "http://127.0.0.1:8000") is None
    assert set_setting(path, "SCENEVOICE_LOCAL_HTTP_MODEL", "tts-1") is None
    env = {"SCENEVOICE_TOOLS_FILE": str(path)}
    assert resolve_setting("SCENEVOICE_LOCAL_HTTP_URL", env).value == "http://127.0.0.1:8000"
    assert resolve_setting("SCENEVOICE_LOCAL_HTTP_MODEL", env).value == "tts-1"


@pytest.mark.parametrize(
    ("value", "accepted"),
    [
        # P1: blank / non-printable rejected
        ("   ", False),
        ("org/repo\n", False),
        # P1: native absolute local directory path accepted; '..' traversal rejected (security: read outside the workspace)
        (os.path.abspath("/models/hf-tts"), True),
        (os.path.abspath("/models/hf-tts") + os.sep + ".." + os.sep + "secret", False),
        # P1: HF HTTPS URL accepted (huggingface.co and hf.co, with/without one trailing slash)
        ("https://huggingface.co/mlx-community/Qwen3-TTS", True),
        ("https://hf.co/mlx-community/Qwen3-TTS/", True),
        # security: read outside the workspace / non-HF or malformed URLs
        ("http://huggingface.co/mlx-community/Qwen3-TTS", False),
        ("https://huggingface.co:443/mlx-community/Qwen3-TTS", False),
        ("https://evil.example/mlx-community/Qwen3-TTS", False),
        ("https://user@huggingface.co/mlx-community/Qwen3-TTS", False),
        ("https://huggingface.co/mlx-community/Qwen3-TTS?download=1", False),
        ("https://huggingface.co/mlx-community/Qwen3-TTS#frag", False),
        ("https://huggingface.co/mlx-community\\Qwen3-TTS", False),
        ("https://huggingface.co/mlx-community/Qwen3-TTS//", False),
        ("https://huggingface.co/mlx-community/model..x", False),
        # P1: repo id accepted; invalid repo ids / relative paths rejected
        ("mlx-community/Qwen3-TTS", True),
        # security: read outside the workspace
        ("mlx-community/model..x", False),
        ("mlx-community\\Qwen3-TTS", False),
        ("./local-model", False),
        ("~/local-model", False),
        ("bare-name", False),
    ],
)
def test_p1_hf_tts_model_validation(value, accepted):
    # P1: SCENEVOICE_HF_TTS_MODEL accepts absolute local dir, HF https URL, or org/repo; rejects traversal/other hosts.
    problem = setting_problem(HF_TTS, value)
    assert (problem is None) is accepted


@pytest.mark.parametrize(
    ("value", "accepted"),
    [
        # P1: Windows drive-rooted absolute path accepted
        (r"C:\models\qwen", True),
        # security: read outside the workspace / SMB network access (UNC, mixed-slash UNC, device paths, '..')
        (r"\\server\share\model", False),
        ("//server/share/model", False),
        (r"/\server\share\model", False),
        (r"\\?\UNC\server\share\model", False),
        (r"\\.\pipe\x", False),
        (r"C:\models\..\secret", False),
    ],
)
def test_security_hf_tts_model_windows_paths_reject_unc_device_and_traversal(monkeypatch, value, accepted):
    # security: read outside the workspace / SMB network access (verified on POSIX via PureWindowsPath).
    monkeypatch.setattr(settings_mod, "Path", PureWindowsPath)
    problem = setting_problem(HF_TTS, value)
    assert (problem is None) is accepted


def test_p1_set_setting_saves_hf_tts_model(tmp_path):
    # P1: tools.env accepts SCENEVOICE_HF_TTS_MODEL.
    path = tmp_path / "tools.env"
    assert set_setting(path, HF_TTS, "mlx-community/Qwen3-TTS") is None
    env = {"SCENEVOICE_TOOLS_FILE": str(path)}
    assert resolve_setting(HF_TTS, env).value == "mlx-community/Qwen3-TTS"
