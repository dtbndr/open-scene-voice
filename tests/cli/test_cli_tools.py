"""`scenevoice tools` through `main`. PATH is always a tmp folder: no real tool is detected or run."""

import json
from pathlib import Path

import pytest

from scenevoice.cli.main import main
from scenevoice.tools.settings import LOCAL_HTTP_ASR_URL, LOCAL_HTTP_URL


@pytest.fixture
def user_bin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "user-bin"
    directory.mkdir()
    monkeypatch.setenv("PATH", str(directory))
    return directory


def report(capsys) -> dict:
    return json.loads(capsys.readouterr().out)


def local_http_report(capsys) -> dict:
    return {tool["name"]: tool for tool in report(capsys)["tools"]}["local-http"]


def test_security_write_outside_workspace_tools_set_and_remove_touch_only_the_tools_file(
    tmp_path, monkeypatch, user_bin, capsys
):
    cwd = tmp_path / "cwd"
    cwd.mkdir()
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("SCENEVOICE_TOOLS_FILE", str(tmp_path / "config" / "tools.env"))
    before = set(tmp_path.rglob("*"))
    value = "http://127.0.0.1:8000"
    assert main(["tools", "set", LOCAL_HTTP_URL, value]) == 0
    added = {tmp_path / "config", tmp_path / "config" / "tools.env"}
    assert set(tmp_path.rglob("*")) - before == added
    capsys.readouterr()
    assert main(["tools", "status"]) == 0
    saved = {s["name"]: (s["value"], s["source"]) for s in report(capsys)["settings"]}
    assert saved[LOCAL_HTTP_URL] == (value, "tools file")
    assert main(["tools", "remove", LOCAL_HTTP_URL]) == 0
    assert set(tmp_path.rglob("*")) - before == added
    assert (tmp_path / "config" / "tools.env").read_text() == ""


def test_p1_tools_set_refuses_invalid_url_and_writes_nothing(tmp_path, monkeypatch, user_bin):
    # P1: wiring for the shared value check.
    path = tmp_path / "config" / "tools.env"
    monkeypatch.setenv("SCENEVOICE_TOOLS_FILE", str(path))
    assert main(["tools", "set", LOCAL_HTTP_URL, "https://example.com"]) == 1
    assert not path.exists()


def test_p1_tools_status_reports_presence_without_running_anything(monkeypatch, user_bin, capsys):
    # P1: status is the cheap look; only check probes the server.
    assert main(["tools", "status"]) == 0
    assert local_http_report(capsys)["available"] is False
    monkeypatch.setenv(LOCAL_HTTP_URL, "http://127.0.0.1:1")
    assert main(["tools", "status"]) == 0
    assert local_http_report(capsys)["available"] is True


def test_p1_tools_status_reports_local_http_only(monkeypatch, user_bin, capsys):
    # P1: tools status lists scenevoice-local first, then local-http (TTS) and local-http-asr (ASR).
    assert main(["tools", "status"]) == 0
    tools = report(capsys)["tools"]
    assert [t["name"] for t in tools] == ["scenevoice-local", "local-http", "local-http-asr"]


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
        monkeypatch.setenv(LOCAL_HTTP_URL, f"http://127.0.0.1:{port}/v1")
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


def test_p1_tools_status_and_check_wire_local_http_asr(monkeypatch, user_bin, capsys):
    # P1: local-http-asr falls back to SCENEVOICE_LOCAL_HTTP_URL when ASR URL is unset,
    # prefers explicit SCENEVOICE_LOCAL_HTTP_ASR_URL, and probes /v1/models on `tools check`.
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
        monkeypatch.setenv(LOCAL_HTTP_URL, f"http://127.0.0.1:{port}/v1")
        assert main(["tools", "check", "--tool", "local-http-asr"]) == 0
        checked = report(capsys)["tools"]
        assert [t["name"] for t in checked] == ["local-http-asr"]
        assert checked[0]["available"] is True
        assert checked[0]["path"] == f"http://127.0.0.1:{port}"

        # Invalid ASR URL must NOT fall back to valid LOCAL_HTTP_URL
        monkeypatch.setenv(LOCAL_HTTP_ASR_URL, "https://example.com")
        assert main(["tools", "status"]) == 0
        by_name = {t["name"]: t for t in report(capsys)["tools"]}
        assert by_name["local-http-asr"]["available"] is False
        assert LOCAL_HTTP_ASR_URL in (by_name["local-http-asr"]["message"] or "")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5.0)


def test_p1_tools_status_and_check_wire_scenevoice_local(tmp_path, monkeypatch, user_bin, capsys):
    # P1: `tools status` detects scenevoice-local via PATH only (runs nothing, omits probe metadata);
    # `tools check --tool scenevoice-local` emits structured starter metadata (models without path,
    # espeak_ready, asr_ready, custom_model, custom_error) on scenevoice-local only.
    import os
    import sys

    ran_marker = tmp_path / "ran.txt"
    payload = {
        "ok": True,
        "data_dir": str(tmp_path / "data"),
        "espeak_data_dir": str(tmp_path / "data" / "espeak-ng-data"),
        "espeak_ready": True,
        "default_tts": "kokoro-en-v0_19",
        "tts_models": [
            {
                "id": "kokoro-en-v0_19",
                "pack": "kokoro",
                "path": "/internal/secret/path/kokoro",
                "model_type": "kokoro",
                "language": "en",
                "sample_rate": 24000,
                "speakers": ["af_heart", "am_adam"],
                "default_speaker": "af_heart",
                "supports_instructions": False,
                "default": True,
            }
        ],
        "asr": {"id": "base.en", "ready": True, "path": "/internal/asr"},
    }
    script = tmp_path / "fake_starter.py"
    script.write_text(
        f"import json, pathlib\n"
        f"pathlib.Path({str(ran_marker)!r}).write_text('ran')\n"
        f"print(json.dumps({payload!r}))\n",
        encoding="utf-8",
    )
    if os.name == "nt":
        exe = user_bin / "scenevoice-local.cmd"
        exe.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = user_bin / "scenevoice-local"
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)

    assert main(["tools", "status"]) == 0
    assert not ran_marker.exists()
    status_by_name = {t["name"]: t for t in report(capsys)["tools"]}
    assert status_by_name["scenevoice-local"]["available"] is True
    assert "models" not in status_by_name["scenevoice-local"]
    assert "models" not in status_by_name["local-http"]

    assert main(["tools", "check", "--tool", "scenevoice-local"]) == 0
    assert ran_marker.exists()
    checked = report(capsys)["tools"]
    assert len(checked) == 1
    entry = checked[0]
    assert entry["name"] == "scenevoice-local"
    assert entry["available"] is True
    assert entry["espeak_ready"] is True
    assert entry["asr_ready"] is True
    assert entry["custom_model"] is None
    assert entry["custom_error"] is None
    assert entry["models"] == [
        {
            "id": "kokoro-en-v0_19",
            "pack": "kokoro",
            "model_type": "kokoro",
            "speakers": ["af_heart", "am_adam"],
            "default_speaker": "af_heart",
            "supports_cloning": False,
            "requires_espeak": True,
        }
    ]
    assert "path" not in entry["models"][0]
