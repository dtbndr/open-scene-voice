"""`scenevoice tools` through `main`. PATH is always a tmp folder: no real tool is detected or run."""

import json
import os
import stat
import sys
from pathlib import Path

import pytest
from tools_helper import fake_tool, fake_whisper_tools

from scenevoice.cli.main import main

WHISPER = "SCENEVOICE_WHISPER_MODEL"


@pytest.fixture
def user_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "user-bin"
    directory.mkdir()
    monkeypatch.setenv("PATH", str(directory))
    return directory


def report(capsys) -> dict:
    return json.loads(capsys.readouterr().out)


def whisper_report(capsys) -> dict:
    return {tool["name"]: tool for tool in report(capsys)["tools"]}["whisper-cli"]


def test_security_write_outside_workspace_tools_set_and_remove_touch_only_the_tools_file(
    tmp_path, monkeypatch, user_bin, capsys
):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("SCENEVOICE_TOOLS_FILE", str(tmp_path / "config" / "tools.env"))
    before = set(tmp_path.rglob("*"))
    value = str(tmp_path / "models" / "it's.bin")
    assert main(["tools", "set", WHISPER, value]) == 0
    added = {tmp_path / "config", tmp_path / "config" / "tools.env"}
    assert set(tmp_path.rglob("*")) - before == added
    capsys.readouterr()
    assert main(["tools", "status"]) == 0
    saved = {s["name"]: (s["value"], s["source"]) for s in report(capsys)["settings"]}
    assert saved[WHISPER] == (value, "tools file")
    assert main(["tools", "remove", WHISPER]) == 0
    assert set(tmp_path.rglob("*")) - before == added
    assert (tmp_path / "config" / "tools.env").read_text() == ""


def test_p1_tools_set_refuses_a_relative_path_and_writes_nothing(tmp_path, monkeypatch, user_bin):
    # P1: wiring for the shared value check.
    path = tmp_path / "config" / "tools.env"
    monkeypatch.setenv("SCENEVOICE_TOOLS_FILE", str(path))
    assert main(["tools", "set", WHISPER, "models/ggml.bin"]) == 1
    assert not path.exists()


def test_p1_tools_status_reports_presence_without_running_anything(tmp_path, monkeypatch, user_bin, capsys):
    # P1: status is the cheap look; only check runs a tool.
    assert main(["tools", "status"]) == 0
    assert whisper_report(capsys)["available"] is False
    model = tmp_path / "ggml-fake.bin"
    model.write_bytes(b"model")
    monkeypatch.setenv(WHISPER, str(model))
    fake_tool(user_bin, "whisper-cli", f"open({str(tmp_path / 'ran')!r}, 'w').close()")
    assert main(["tools", "status"]) == 0
    assert whisper_report(capsys)["available"] is True
    assert not (tmp_path / "ran").exists()


@pytest.mark.parametrize(("written", "available"), [(b'{"transcription": []}', True), (b"not json", False)])
def test_p1_whisper_is_available_only_after_a_run_that_wrote_readable_json(
    tmp_path, monkeypatch, capsys, written, available
):
    # P1: a broken whisper-cli is never shown as usable; silence heard as no words still passes.
    # security: the smoke run's folder is private and removed.
    for name, value in fake_whisper_tools(tmp_path, written).items():
        monkeypatch.setenv(name, value)
    record = tmp_path / "record.json"
    whisper = Path(tmp_path / "user-bin" / ("whisper-cli.cmd" if sys.platform == "win32" else "whisper-cli"))
    whisper.write_text(
        whisper.read_text(encoding="utf-8")
        + f"\nimport json\nopen({str(record)!r}, 'w').write(json.dumps({{'cwd': os.getcwd(), 'mode': os.stat('.').st_mode}}))\n",
        encoding="utf-8",
    )
    assert main(["tools", "check"]) == 0
    tool = whisper_report(capsys)
    assert tool["available"] is available and os.path.normcase(tool["path"]) == os.path.normcase(str(whisper))
    seen = json.loads(record.read_text())
    if sys.platform != "win32":
        assert stat.S_IMODE(seen["mode"]) == 0o700
    assert not Path(seen["cwd"]).exists()


def test_p1_tools_check_with_tool_runs_only_that_tool(tmp_path, monkeypatch, capsys):
    # P1: per-tool check lets the web server run each tool with its own timeout and re-check one tool on change.
    for name, value in fake_whisper_tools(tmp_path, b'{"transcription": []}').items():
        monkeypatch.setenv(name, value)
    assert main(["tools", "check", "--tool", "whisper-cli"]) == 0
    tools = report(capsys)["tools"]
    assert [t["name"] for t in tools] == ["whisper-cli"]
    assert tools[0]["available"] is True


def test_p1_tools_status_and_check_wire_local_http(monkeypatch, user_bin, capsys):
    # P1: `tools status` reports `local-http` without network I/O; `tools check --tool local-http` probes /v1/models.
    import http.server
    import threading

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            pass

        def do_GET(self):
            body = b'{"data": []}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        monkeypatch.setenv("SCENEVOICE_LOCAL_HTTP_URL", f"http://127.0.0.1:{port}/v1")
        assert main(["tools", "status"]) == 0
        by_name = {t["name"]: t for t in report(capsys)["tools"]}
        assert by_name["local-http"]["available"] is True
        assert by_name["local-http"]["path"] == f"http://127.0.0.1:{port}"

        assert main(["tools", "check", "--tool", "local-http"]) == 0
        checked = report(capsys)["tools"]
        assert [t["name"] for t in checked] == ["local-http"]
        assert checked[0]["available"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5.0)


def test_p1_tools_status_and_check_wire_hf_tts_with_optional_speakers(tmp_path, monkeypatch, user_bin, capsys):
    # P1: `tools status` reports `scenevoice-hf-tts` without spawning and omits `speakers`;
    # `tools check --tool scenevoice-hf-tts` runs `--check` and includes `speakers` only for tools that report them.
    model_dir = tmp_path / "hf-model"
    model_dir.mkdir()
    (model_dir / "config.json").write_text('{"model_type": "vits"}', encoding="utf-8")
    ran_marker = tmp_path / "ran"
    fake_tool(
        user_bin,
        "scenevoice-hf-tts",
        "import json\n"
        f"open({str(ran_marker)!r}, 'w').write('ran')\n"
        "print(json.dumps({'ok': True, 'model': 'local', 'backend': 'transformers', "
        "'speakers': ['vivian', 'ryan'], 'supports_instructions': True}))",
    )
    monkeypatch.setenv("SCENEVOICE_HF_TTS_MODEL", str(model_dir))

    assert main(["tools", "status"]) == 0
    by_name = {t["name"]: t for t in report(capsys)["tools"]}
    assert "scenevoice-hf-tts" in by_name
    assert by_name["scenevoice-hf-tts"]["available"] is True
    assert "speakers" not in by_name["scenevoice-hf-tts"]
    assert "speakers" not in by_name["whisper-cli"]
    assert not ran_marker.exists()

    assert main(["tools", "check", "--tool", "scenevoice-hf-tts"]) == 0
    checked = report(capsys)["tools"]
    assert [t["name"] for t in checked] == ["scenevoice-hf-tts"]
    assert checked[0]["available"] is True
    assert checked[0]["speakers"] == ["vivian", "ryan"]
    assert ran_marker.exists()
