"""Web integration tests for Local HTTP TTS (WS63 slice C): catalog, tools routes, loopback readiness, and SSRF guard."""

from __future__ import annotations

import http.server
import json
import os
import sys
import threading
import time
from contextlib import contextmanager
from typing import Any

from scenevoice.web.get_catalog import get_catalog
from scenevoice.web.register_tools_routes import register_tools_routes
from scenevoice.web.request import Request
from scenevoice.web.tools_cache import TOOL_TIMEOUTS, CachedTool, ToolsCache


def _wait_until(predicate: Any, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


@contextmanager
def _loopback_models_stub():
    """Minimal offline loopback HTTP server returning 200 JSON on GET /v1/models."""

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            pass

        def do_GET(self) -> None:
            body = b'{"data": []}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(5.0)


def _child_env(tools_file, keys_file) -> dict[str, str]:
    env = {
        "PATH": "",
        "SCENEVOICE_TOOLS_FILE": str(tools_file),
        "SCENEVOICE_KEYS_FILE": str(keys_file),
    }
    if sys.platform == "win32":
        for key in ("COMSPEC", "SYSTEMROOT"):
            if key in os.environ:
                env[key] = os.environ[key]
    return env


def test_p1_catalog_lists_local_http_capabilities_and_follows_tools_cache(tmp_path):
    # P1: GET /api/catalog exposes local_http capabilities (voices=None, accepts_instruction=True, env_names=[])
    # and derives installed/checking from ToolsCache.
    cache = ToolsCache(cwd=tmp_path, env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    handler = get_catalog({}, tools_cache=cache)["/api/catalog"]["GET"]

    body = json.loads(handler(Request("GET", "/api/catalog")).body)
    spec = body["providers"]["local_http"]
    assert spec == {
        "id": "local_http",
        "models": ["local-http"],
        "env_names": [],
        "voices": None,
        "accepts_custom_model": False,
        "accepts_instruction": True,
        "installed": {"local-http": False},
        "checking": False,
        "cloning_by_model": {"local-http": "both"},
        "markup_by_model": {
            "local-http": {"native_pauses": False, "cues": [], "spans": []},
        },
    }

    with cache._lock:
        cache._tools["local-http"] = CachedTool("checking")
    checking_spec = json.loads(handler(Request("GET", "/api/catalog")).body)["providers"]["local_http"]
    assert checking_spec["installed"] == {"local-http": False}
    assert checking_spec["checking"] is True

    with cache._lock:
        cache._tools["local-http"] = CachedTool("ready", path="http://127.0.0.1:8000")
    ready_spec = json.loads(handler(Request("GET", "/api/catalog")).body)["providers"]["local_http"]
    assert ready_spec["installed"] == {"local-http": True}
    assert ready_spec["checking"] is False


def test_security_write_outside_workspace_local_http_settings_save_only_to_tools_env_and_probe_loopback(tmp_path):
    # security (write outside workspace) + P1 readiness: PUT /api/tools/SCENEVOICE_LOCAL_HTTP_{URL,MODEL} writes only
    # to tools.env (never keys.env), triggers background local-http probe (15s timeout), and GET /api/tools reports ready.
    assert TOOL_TIMEOUTS["local-http"] == 15.0

    cfg_dir = tmp_path / "cfg"
    tools_file = cfg_dir / "tools.env"
    keys_file = cfg_dir / "keys.env"
    env = _child_env(tools_file, keys_file)

    with _loopback_models_stub() as url:
        cache = ToolsCache(cwd=tmp_path, env=env)
        try:
            routes = register_tools_routes(cwd=tmp_path, environ=env, cache=cache)

            resp = routes["/api/tools/SCENEVOICE_LOCAL_HTTP_URL"]["PUT"](
                Request("PUT", "/api/tools/SCENEVOICE_LOCAL_HTTP_URL", json_body={"value": url})
            )
            assert resp.status == 200
            assert tools_file.exists()
            assert not keys_file.exists()
            assert sorted(p.name for p in cfg_dir.iterdir()) == ["tools.env"]
            assert _wait_until(lambda: cache.tool_state("local-http") == "ready", timeout=10.0)

            model_resp = routes["/api/tools/SCENEVOICE_LOCAL_HTTP_MODEL"]["PUT"](
                Request("PUT", "/api/tools/SCENEVOICE_LOCAL_HTTP_MODEL", json_body={"value": "kokoro-v1"})
            )
            assert model_resp.status == 200
            assert not keys_file.exists()
            assert sorted(p.name for p in cfg_dir.iterdir()) == ["tools.env"]
            assert _wait_until(lambda: cache.tool_state("local-http") == "ready", timeout=10.0)

            get_resp = routes["/api/tools"]["GET"](Request("GET", "/api/tools"))
            assert get_resp.status == 200
            view = json.loads(get_resp.body)
            tool_entry = next(t for t in view["tools"] if t["name"] == "local-http")
            assert tool_entry["state"] == "ready"
            assert tool_entry["available"] is True
            assert tool_entry["path"] == url

            settings_by_name = {s["name"]: s for s in view["settings"]}
            assert settings_by_name["SCENEVOICE_LOCAL_HTTP_URL"]["value"] == url
            assert settings_by_name["SCENEVOICE_LOCAL_HTTP_URL"]["source"] == "tools file"
            assert settings_by_name["SCENEVOICE_LOCAL_HTTP_MODEL"]["value"] == "kokoro-v1"
            assert settings_by_name["SCENEVOICE_LOCAL_HTTP_MODEL"]["source"] == "tools file"

            del_resp = routes["/api/tools/SCENEVOICE_LOCAL_HTTP_URL"]["DELETE"](
                Request("DELETE", "/api/tools/SCENEVOICE_LOCAL_HTTP_URL")
            )
            assert del_resp.status == 200
            assert _wait_until(lambda: cache.tool_state("local-http") == "not_ready", timeout=10.0)
        finally:
            cache.shutdown()


def test_security_local_http_web_rejects_non_loopback_url_with_400_bad_request(tmp_path):
    # security (key leak / SSRF loopback perimeter): non-loopback URL is rejected with 400 bad_request and never persisted.
    tools_file = tmp_path / "cfg" / "tools.env"
    keys_file = tmp_path / "cfg" / "keys.env"
    env = _child_env(tools_file, keys_file)

    cache = ToolsCache(cwd=tmp_path, env=env)
    try:
        routes = register_tools_routes(cwd=tmp_path, environ=env, cache=cache)
        resp = routes["/api/tools/SCENEVOICE_LOCAL_HTTP_URL"]["PUT"](
            Request("PUT", "/api/tools/SCENEVOICE_LOCAL_HTTP_URL", json_body={"value": "http://example.com:8000"})
        )
        assert resp.status == 400
        body = json.loads(resp.body)
        assert body["error"]["kind"] == "bad_request"
        assert not tools_file.exists()
    finally:
        cache.shutdown()


def test_p1_catalog_aligner_checking_follows_local_http_asr_cache_state(tmp_path):
    # P1 (Review readiness): GET /api/catalog reflects local_http_aligner_checking from ToolsCache's local-http-asr state.
    cache = ToolsCache(cwd=tmp_path, env={"SCENEVOICE_TOOLS_FILE": str(tmp_path / "tools.env")})
    handler = get_catalog({}, tools_cache=cache)["/api/catalog"]["GET"]

    assert json.loads(handler(Request("GET", "/api/catalog")).body)["local_http_aligner_checking"] is False
    with cache._lock:
        cache._tools["local-http-asr"] = CachedTool("checking")
    cat = json.loads(handler(Request("GET", "/api/catalog")).body)
    assert cat["local_http_aligner_checking"] is True
    assert cat["aligner_checking"] is False
    with cache._lock:
        cache._tools["local-http-asr"] = CachedTool("ready", path="http://127.0.0.1:8001")
    assert json.loads(handler(Request("GET", "/api/catalog")).body)["local_http_aligner_checking"] is False


def test_p1_asr_only_config_marks_aligner_ready_without_marking_tts_installed(tmp_path):
    # P1 (Review readiness): setting SCENEVOICE_LOCAL_HTTP_ASR_URL without SCENEVOICE_LOCAL_HTTP_URL marks
    # local-http-asr ready (local_http_aligner_ready=True) while keeping local-http TTS installed={"local-http": False}.
    from scenevoice.web.get_project_detail import get_project_detail

    ws = tmp_path / "ws"
    (ws / "p").mkdir(parents=True)
    launch = tmp_path / "launch"
    launch.mkdir(mode=0o700)
    tools_file = tmp_path / "cfg" / "tools.env"
    keys_file = tmp_path / "cfg" / "keys.env"
    env = _child_env(tools_file, keys_file)

    with _loopback_models_stub() as url:
        cache = ToolsCache(cwd=tmp_path, env=env)
        try:
            routes = register_tools_routes(cwd=tmp_path, environ=env, cache=cache)
            resp = routes["/api/tools/SCENEVOICE_LOCAL_HTTP_ASR_URL"]["PUT"](
                Request("PUT", "/api/tools/SCENEVOICE_LOCAL_HTTP_ASR_URL", json_body={"value": url})
            )
            assert resp.status == 200
            assert _wait_until(lambda: cache.tool_state("local-http-asr") == "ready", timeout=10.0)
            assert cache.tool_state("local-http") == "not_ready"

            catalog_body = json.loads(
                get_catalog(env, tools_cache=cache)["/api/catalog"]["GET"](Request("GET", "/api/catalog")).body
            )
            assert catalog_body["providers"]["local_http"]["installed"] == {"local-http": False}
            assert catalog_body["local_http_aligner_checking"] is False

            detail_handler = get_project_detail(
                lambda: ws, "p", None, lambda *a, **k: None, launch, threading.Lock(), lambda: False, env, cache
            )
            detail_body = json.loads(detail_handler(Request("GET", "/api/projects/p")).body)
            assert detail_body["local_http_aligner_ready"] is True
            assert detail_body["local_http_aligner_checking"] is False
            assert detail_body["aligner_ready"] is False
        finally:
            cache.shutdown()
