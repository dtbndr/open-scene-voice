"""Web tools cache and `/api/tools` routes (WS60 slice G)."""

import http.server
import json
import os
import sys
import threading
import time

from tools_helper import tool_env
from web_http_helper import make_request, parse_response, raw_exchange

from scenevoice.web import cookie_name
from scenevoice.web.get_catalog import get_catalog
from scenevoice.web.request import Request


def _wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


def test_p1_tools_cache_per_tool_timeouts_nonblocking_checking_and_process_group_shutdown(tmp_path):
    # P1: slow smoke does not block catalog/tools and reports checking;
    # shutdown kills running check child + its process group.
    from scenevoice.web.tools_cache import TOOL_TIMEOUTS, ToolsCache

    assert TOOL_TIMEOUTS == {"scenevoice-local": 15.0, "local-http": 15.0, "local-http-asr": 15.0}

    pid_file = tmp_path / "child.pid"
    started = tmp_path / "started"
    stub = tmp_path / "stub_cli.py"
    stub.write_text(
        "import json, os, subprocess, sys, time\n"
        "from pathlib import Path\n"
        "args = sys.argv[1:]\n"
        "if args[:2] == ['tools', 'status']:\n"
        "    print('{\"path\": \"/tmp/t.env\", \"tools\": [], \"settings\": []}')\n"
        "    raise SystemExit(0)\n"
        "if args[:2] == ['tools', 'check']:\n"
        "    tool = args[args.index('--tool') + 1]\n"
        "    if tool == 'local-http':\n"
        "        grand = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        f"        Path({str(pid_file)!r}).write_text(str(os.getpid()) + ',' + str(grand.pid))\n"
        f"        Path({str(started)!r}).touch()\n"
        "        time.sleep(30)\n"
        "    print(json.dumps({'path': '/tmp/t.env', 'tools': [{'name': tool, 'available': True, 'path': '/bin/' + tool, 'message': None}], 'settings': []}))\n"
        "    raise SystemExit(0)\n"
    )

    cache = ToolsCache(
        cwd=tmp_path,
        env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")},
        prefix=[sys.executable, str(stub)],
    )
    try:
        cache.start()
        assert _wait_until(started.exists, timeout=5.0)
        # Synchronize on both scenevoice-local and local-http-asr settling so concurrent startup never flakes:
        assert _wait_until(
            lambda: cache.tool_state("scenevoice-local") == "ready"
            and cache.tool_state("local-http-asr") == "ready",
            timeout=5.0,
        )
        # Non-blocking catalog check while local-http is still running:
        cat_resp = get_catalog({}, tools_cache=cache)["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
        cat = json.loads(cat_resp.body)
        assert cat["aligner_checking"] is False
        assert cat["local_http_aligner_checking"] is False
        assert cat["providers"]["local_http"]["checking"] is True
        assert cache.tool_state("local-http") == "checking"
    finally:
        cache.shutdown()

    pids = [int(p) for p in pid_file.read_text().split(",")]
    # On POSIX, ToolsCache kills the whole process group (child + grandchild).
    # On Windows, proc.kill() terminates the direct child; clean up the sleeper grandchild.
    checked_pids = pids[:1] if sys.platform == "win32" else pids
    try:
        for pid in checked_pids:
            assert _wait_until(lambda p=pid: _pid_gone(p), timeout=3.0), f"pid {pid} still alive after shutdown"
    finally:
        if sys.platform == "win32" and len(pids) > 1 and not _pid_gone(pids[1]):
            try:
                os.kill(pids[1], 9)
            except OSError:
                pass


def _pid_gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return False
    except OSError:
        return True


def test_security_write_outside_workspace_tools_routes_and_cache_recheck(tmp_path):
    # security (write outside workspace): PUT/DELETE /api/tools/* write only to the tools file and re-run that tool's check.
    from scenevoice.web.register_tools_routes import register_tools_routes
    from scenevoice.web.tools_cache import ToolsCache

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
    tools_file = tmp_path / "cfg" / "tools.env"
    env = tool_env({"PATH": str(tmp_path / "empty"), "SCENEVOICE_TOOLS_FILE": str(tools_file)})
    cache = ToolsCache(cwd=tmp_path, env=env)
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        cache.start()
        assert _wait_until(
            lambda: cache.tool_state("local-http") == "not_ready", timeout=20.0
        ), f"local-http state={cache.tool_state('local-http')!r}"

        routes = register_tools_routes(cwd=tmp_path, environ=env, cache=cache)
        # PUT saves server URL to tools.env and triggers re-check of local-http
        resp = routes["/api/tools/SCENEVOICE_LOCAL_HTTP_URL"]["PUT"](
            Request("PUT", "/api/tools/SCENEVOICE_LOCAL_HTTP_URL", json_body={"value": url})
        )
        assert resp.status == 200
        assert tools_file.exists()
        assert _wait_until(
            lambda: cache.tool_state("local-http") == "ready", timeout=15.0
        ), f"local-http state={cache.tool_state('local-http')!r}"

        # POST /api/tools/check re-runs the named tool
        check_resp = routes["/api/tools/check"]["POST"](
            Request("POST", "/api/tools/check", json_body={"tool": "local-http"})
        )
        assert check_resp.status == 200
        assert _wait_until(
            lambda: cache.tool_state("local-http") == "ready", timeout=15.0
        ), f"local-http state={cache.tool_state('local-http')!r}"

        # DELETE removes setting and re-runs local-http -> not_ready
        del_resp = routes["/api/tools/SCENEVOICE_LOCAL_HTTP_URL"]["DELETE"](
            make_request("DELETE", "/api/tools/SCENEVOICE_LOCAL_HTTP_URL")
        )
        assert del_resp.status == 200
        assert _wait_until(
            lambda: cache.tool_state("local-http") == "not_ready", timeout=15.0
        ), f"local-http state={cache.tool_state('local-http')!r}"
    finally:
        cache.shutdown()
        server.shutdown()
        server.server_close()
        thread.join(5.0)


def test_security_cross_origin_tools_write_rejected_by_gate(recorder, tmp_path):
    # security (cross-origin request): write routes under /api/tools sit behind the token/host/origin gate.
    env = {"PATH": str(tmp_path / "empty"), "SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}
    results = []

    def serve(server):
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            recorder.out += recorder.capsys.readouterr().out
            token = recorder.link().split("token=")[1]
            for method, path, body in [
                ("PUT", "/api/tools/SCENEVOICE_LOCAL_HTTP_URL", {"value": "http://127.0.0.1:8000"}),
                ("POST", "/api/tools/check", {"tool": "local-http"}),
            ]:
                payload = json.dumps(body).encode()
                raw = raw_exchange(
                    server.port,
                    (
                        f"{method} {path} HTTP/1.0\r\n"
                        f"Host: 127.0.0.1:{server.port}\r\n"
                        "Origin: https://evil.example\r\n"
                        f"Cookie: {cookie_name(server.port)}={token}\r\n"
                        "Content-Type: application/json\r\n"
                        f"Content-Length: {len(payload)}\r\n\r\n"
                    ).encode()
                    + payload,
                )
                results.append(parse_response(raw))
        finally:
            server.shutdown()
            thread.join(5)

    assert recorder.run(serve=serve, no_open=True, environ=env) == 0
    assert [r.status for r in results] == [403, 403]
    assert not (tmp_path / "tools.env").exists()


def test_p1_project_detail_tts_checking_does_not_mark_aligner_ready_or_checking(tmp_path):
    # P1: local-http (TTS) checking does not mark aligner_ready or aligner_checking True when local-http-asr is not ready.
    from scenevoice.web.get_project_detail import get_project_detail
    from scenevoice.web.tools_cache import ToolsCache

    ws = tmp_path / "ws"
    (ws / "p").mkdir(parents=True)
    launch = tmp_path / "launch"
    launch.mkdir(mode=0o700)
    cache = ToolsCache(cwd=tmp_path, env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    with cache._lock:
        cache._tools["local-http"] = cache._tools["local-http"].__class__("checking")

    handler = get_project_detail(
        lambda: ws, "p", None, lambda *a, **k: None, launch, threading.Lock(), lambda: False, {}, cache
    )
    body = json.loads(handler(Request("GET", "/api/projects/p")).body)
    assert body["aligner_ready"] is False
    assert body["aligner_checking"] is False


def test_p1_tools_cache_and_routes_cover_local_http_settings(tmp_path):
    # P1: ToolsCache and register_tools_routes cover starter + local-http/asr/design timeouts and all 7 settings.
    from scenevoice.web.register_tools_routes import register_tools_routes
    from scenevoice.web.tools_cache import SETTING_TOOLS, TOOL_TIMEOUTS, ToolsCache

    assert TOOL_TIMEOUTS == {"scenevoice-local": 15.0, "local-http": 15.0, "local-http-asr": 15.0}
    assert SETTING_TOOLS == {
        "SCENEVOICE_LOCAL_TTS_MODEL": ("scenevoice-local",),
        "SCENEVOICE_LOCAL_HTTP_URL": ("local-http", "local-http-asr"),
        "SCENEVOICE_LOCAL_HTTP_MODEL": ("local-http",),
        "SCENEVOICE_LOCAL_HTTP_ASR_URL": ("local-http-asr",),
        "SCENEVOICE_LOCAL_HTTP_ASR_MODEL": ("local-http-asr",),
        "SCENEVOICE_LOCAL_HTTP_DESIGN_URL": ("local-http",),
        "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL": ("local-http",),
    }
    env = {"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")}
    cache = ToolsCache(cwd=tmp_path, env=env)
    routes = register_tools_routes(cwd=tmp_path, environ=env, cache=cache)
    for name in (
        "SCENEVOICE_LOCAL_TTS_MODEL",
        "SCENEVOICE_LOCAL_HTTP_URL",
        "SCENEVOICE_LOCAL_HTTP_MODEL",
        "SCENEVOICE_LOCAL_HTTP_ASR_URL",
        "SCENEVOICE_LOCAL_HTTP_ASR_MODEL",
        "SCENEVOICE_LOCAL_HTTP_DESIGN_URL",
        "SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL",
    ):
        assert f"/api/tools/{name}" in routes


def test_p1_tools_routes_recheck_expected_tools_for_tts_and_asr_settings(tmp_path, monkeypatch):
    # P1: PUT/DELETE on shared URL re-checks both tools; ASR settings re-check only local-http-asr (no KeyError).
    from scenevoice.web.register_tools_routes import register_tools_routes
    from scenevoice.web.tools_cache import ToolsCache

    tools_file = tmp_path / "cfg" / "tools.env"
    env = tool_env({"PATH": str(tmp_path / "empty"), "SCENEVOICE_TOOLS_FILE": str(tools_file)})
    cache = ToolsCache(cwd=tmp_path, env=env)
    started_checks: list[tuple[str, ...]] = []
    monkeypatch.setattr(cache, "start_check", lambda names=None: started_checks.append(tuple(names or ())))
    monkeypatch.setattr(cache, "refresh_settings", lambda: None)

    routes = register_tools_routes(cwd=tmp_path, environ=env, cache=cache)
    assert routes["/api/tools/SCENEVOICE_LOCAL_HTTP_URL"]["PUT"](
        Request("PUT", "/api/tools/SCENEVOICE_LOCAL_HTTP_URL", json_body={"value": "http://127.0.0.1:8000"})
    ).status == 200
    assert routes["/api/tools/SCENEVOICE_LOCAL_HTTP_URL"]["DELETE"](
        make_request("DELETE", "/api/tools/SCENEVOICE_LOCAL_HTTP_URL")
    ).status == 200
    assert routes["/api/tools/SCENEVOICE_LOCAL_HTTP_ASR_URL"]["PUT"](
        Request("PUT", "/api/tools/SCENEVOICE_LOCAL_HTTP_ASR_URL", json_body={"value": "http://127.0.0.1:8001"})
    ).status == 200
    assert routes["/api/tools/SCENEVOICE_LOCAL_HTTP_ASR_URL"]["DELETE"](
        make_request("DELETE", "/api/tools/SCENEVOICE_LOCAL_HTTP_ASR_URL")
    ).status == 200
    assert routes["/api/tools/SCENEVOICE_LOCAL_HTTP_ASR_MODEL"]["PUT"](
        Request("PUT", "/api/tools/SCENEVOICE_LOCAL_HTTP_ASR_MODEL", json_body={"value": "whisper-1"})
    ).status == 200
    assert routes["/api/tools/SCENEVOICE_LOCAL_HTTP_ASR_MODEL"]["DELETE"](
        make_request("DELETE", "/api/tools/SCENEVOICE_LOCAL_HTTP_ASR_MODEL")
    ).status == 200

    assert started_checks == [
        ("local-http", "local-http-asr"),
        ("local-http", "local-http-asr"),
        ("local-http-asr",),
        ("local-http-asr",),
        ("local-http-asr",),
        ("local-http-asr",),
    ]


def test_p1_tools_routes_save_remove_design_settings_and_recheck_local_http(tmp_path, monkeypatch):
    # P1: PUT/DELETE on VoiceDesign URL/model routes save/remove settings and re-check local-http.
    from scenevoice.web.register_tools_routes import register_tools_routes
    from scenevoice.web.tools_cache import ToolsCache

    tools_file = tmp_path / "cfg" / "tools.env"
    env = tool_env({"PATH": str(tmp_path / "empty"), "SCENEVOICE_TOOLS_FILE": str(tools_file)})
    cache = ToolsCache(cwd=tmp_path, env=env)
    started_checks: list[tuple[str, ...]] = []
    monkeypatch.setattr(cache, "start_check", lambda names=None: started_checks.append(tuple(names or ())))
    monkeypatch.setattr(cache, "refresh_settings", lambda: None)

    routes = register_tools_routes(cwd=tmp_path, environ=env, cache=cache)
    assert "/api/tools/SCENEVOICE_LOCAL_HTTP_DESIGN_URL" in routes
    assert "/api/tools/SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL" in routes

    assert routes["/api/tools/SCENEVOICE_LOCAL_HTTP_DESIGN_URL"]["PUT"](
        Request("PUT", "/api/tools/SCENEVOICE_LOCAL_HTTP_DESIGN_URL", json_body={"value": "http://127.0.0.1:8002"})
    ).status == 200
    assert routes["/api/tools/SCENEVOICE_LOCAL_HTTP_DESIGN_URL"]["DELETE"](
        make_request("DELETE", "/api/tools/SCENEVOICE_LOCAL_HTTP_DESIGN_URL")
    ).status == 200
    assert routes["/api/tools/SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL"]["PUT"](
        Request(
            "PUT",
            "/api/tools/SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL",
            json_body={"value": "Qwen3-TTS-VoiceDesign"},
        )
    ).status == 200
    assert routes["/api/tools/SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL"]["DELETE"](
        make_request("DELETE", "/api/tools/SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL")
    ).status == 200

    assert started_checks == [
        ("local-http",),
        ("local-http",),
        ("local-http",),
        ("local-http",),
    ]


def test_p1_tools_cache_view_includes_detected_platform_and_version(tmp_path):
    # P1: ToolsCache.view() exposes normalized platform (os/arch) and non-empty app version for OS-aware setup guides.
    from scenevoice.web.tools_cache import ToolsCache, detect_platform

    assert detect_platform("darwin", "arm64") == {"os": "macos", "arch": "arm64"}
    assert detect_platform("darwin", "x86_64") == {"os": "macos", "arch": "x64"}
    assert detect_platform("linux", "x86_64") == {"os": "linux", "arch": "x64"}
    assert detect_platform("win32", "AMD64") == {"os": "windows", "arch": "x64"}

    cache = ToolsCache(cwd=tmp_path, env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    view = cache.view()
    assert view["platform"]["os"] in ("macos", "linux", "windows")
    assert view["platform"]["arch"] in ("arm64", "x64", "other")
    assert isinstance(view["version"], str) and view["version"].strip() != ""
