"""Tool settings: where they are read from and which values are accepted."""

import os

import pytest

from scenevoice.tools.settings import resolve_setting, tools_file_path

WHISPER = "SCENEVOICE_WHISPER_MODEL"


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
        ("SCENEVOICE_QWEN_MODEL", "mlx-community/Qwen3-TTS", True),
        # security: read outside the workspace
        ("SCENEVOICE_QWEN_MODEL", "mlx-community/model..x", False),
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
