"""End-to-end MCPServer tool tests via in-memory Client(server) (P0/P1 security and contract rules)."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any

import mcp.types as types
from mcp.client import Client

from scenevoice.mcp.server import McpServerBundle, create_mcp_server

# ---------------------------------------------------------------------------
# Fake isolated CLI harness (real subprocess via McpRunner, zero hosted calls)
# ---------------------------------------------------------------------------

_FAKE_CLI_SOURCE = textwrap.dedent(
    """
    import hashlib
    import json
    import os
    import sys
    import time
    from pathlib import Path

    state_file = Path(os.environ["FAKE_CLI_STATE"])
    log_file = Path(os.environ["FAKE_CLI_LOG"])
    argv = sys.argv[1:]
    stdin_bytes = sys.stdin.buffer.read() if not sys.stdin.isatty() else b""

    entry = {
        "argv": argv,
        "stdin": stdin_bytes.decode("utf-8", errors="replace"),
        "stdin_sha256": hashlib.sha256(stdin_bytes).hexdigest(),
        "cwd": os.getcwd(),
    }
    with log_file.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\\n")

    state = json.loads(state_file.read_text(encoding="utf-8"))
    cmd = argv[0] if argv else ""

    def emit_progress(command: str, ok_msg: str, notes=()):
        for n in notes:
            sys.stderr.write(json.dumps({"command": command, "event": "note", "message": n}) + "\\n")
        sys.stderr.write(json.dumps({"command": command, "event": "ok", "message": ok_msg}) + "\\n")

    def flag_val(prefix: str):
        for i, a in enumerate(argv):
            if a.startswith(prefix + "="):
                return a.split("=", 1)[1]
            if a == prefix and i + 1 < len(argv):
                return argv[i + 1]
        return None

    if cmd == "keys" and argv[1:2] == ["status"]:
        print(json.dumps(state["keys_status"]))
        sys.exit(0)

    if cmd == "tools" and argv[1:2] in (["status"], ["check"]):
        print(json.dumps(state["tools_status"]))
        sys.exit(0)

    if cmd == "plan":
        script_file = Path(argv[-1])
        text = script_file.read_text(encoding="utf-8")
        if state.get("plan_fail_with_host_path"):
            sys.stderr.write(f"scenevoice plan: FAIL {script_file}: bad script\\n")
            sys.exit(1)
        plan_obj = {"scenes": [{"ordinal": 1, "body": text.strip()}]}
        print(json.dumps(plan_obj))
        emit_progress("plan", "planned 1 scene")
        sys.exit(0)

    if cmd == "pack":
        target_dir = argv[-1]
        emit_progress("pack", f"packed {target_dir}", notes=["manifest written"])
        sys.exit(0)

    if cmd == "synth":
        out_dir = flag_val("--out")
        is_dry = "--dry-run" in argv
        if is_dry:
            dry_seq = state.get("synth_dry_run_seq")
            if dry_seq:
                idx = state.get("synth_dry_run_idx", 0)
                payload = dict(dry_seq[min(idx, len(dry_seq) - 1)])
                state["synth_dry_run_idx"] = idx + 1
                state_file.write_text(json.dumps(state), encoding="utf-8")
            else:
                payload = dict(state["synth_dry_run"])
            payload.setdefault("out_dir", out_dir)
            print(json.dumps(payload))
            sys.exit(0)
        if state.get("synth_sleep"):
            time.sleep(float(state["synth_sleep"]))
        if state.get("synth_write_record_on_run") and out_dir:
            Path(out_dir).mkdir(parents=True, exist_ok=True)
            (Path(out_dir) / "synth_record.json").write_text(
                json.dumps(state["synth_write_record_on_run"]), encoding="utf-8"
            )
        emit_progress("synth", f"synthesized into {out_dir}", notes=["1 scene done"])
        sys.exit(0)

    if cmd == "align":
        pack_dir = argv[-1]
        is_dry = "--dry-run" in argv
        if is_dry:
            rec_path = Path(pack_dir) / "synth_record.json"
            if state.get("align_dry_run_follows_record") and rec_path.is_file():
                rec = json.loads(rec_path.read_text(encoding="utf-8"))
                hosted = bool(rec.get("needs_hosted", False))
                payload = {
                    "command": "align",
                    "dry_run": True,
                    "aligner": flag_val("--aligner"),
                    "hosted": hosted,
                    "hosted_requests": 1 if hosted else 0,
                    "total_scenes": 1,
                    "record_scenes": [] if hosted else [1],
                    "local_scenes": [],
                    "hosted_scenes": [1] if hosted else [],
                    "local_aligner": None,
                    "dir": pack_dir,
                    "notes": [],
                }
            else:
                dry_seq = state.get("align_dry_run_seq")
                if dry_seq:
                    idx = state.get("align_dry_run_idx", 0)
                    payload = dict(dry_seq[min(idx, len(dry_seq) - 1)])
                    state["align_dry_run_idx"] = idx + 1
                    state_file.write_text(json.dumps(state), encoding="utf-8")
                else:
                    payload = dict(state["align_dry_run"])
                payload.setdefault("dir", pack_dir)
            print(json.dumps(payload))
            sys.exit(0)
        emit_progress("align", f"aligned {pack_dir}", notes=["timings written"])
        sys.exit(0)

    if cmd == "speak":
        out_path = flag_val("--out")
        is_dry = "--dry-run" in argv
        if is_dry:
            payload = dict(state["speak_dry_run"])
            payload.setdefault("out_path", out_path)
            print(json.dumps(payload))
            sys.exit(0)
        if out_path:
            Path(out_path).write_bytes(b"RIFF-FAKE-SPEAK-" + stdin_bytes)
        emit_progress("speak", f"spoke to {out_path}")
        sys.exit(0)

    if cmd == "beats":
        out_path = flag_val("--out")
        script_path = Path(argv[-1])
        script_text = script_path.read_text(encoding="utf-8")
        if state.get("beats_raw_fail"):
            if out_path:
                Path(out_path).write_text("RAW-BROKEN-JSON:" + script_text, encoding="utf-8")
            sys.stderr.write("scenevoice beats: FAIL invalid JSON reply\\n")
            sys.exit(1)
        if out_path:
            Path(out_path).write_text(json.dumps({"beats": [script_text.strip()]}), encoding="utf-8")
        emit_progress("beats", f"wrote beats for {script_path.name}", notes=["1 beat"])
        sys.exit(0)

    if cmd == "voices":
        sub = argv[1]
        if sub == "list":
            print(json.dumps(state.get("voices_list", [])))
            sys.exit(0)
        if sub == "show":
            slug = argv[2]
            rec = state.get("voices_by_slug", {}).get(slug)
            if rec is None:
                sys.stderr.write(f"scenevoice voices: FAIL voice not found: {slug}\\n")
                sys.exit(1)
            print(json.dumps(rec))
            sys.exit(0)
        if sub == "add":
            slug = argv[2]
            wav_p = Path(argv[3])
            rec = {"slug": slug, "sha256": hashlib.sha256(wav_p.read_bytes()).hexdigest(), "elevenlabs": None}
            print(json.dumps(rec))
            sys.exit(0)
        if sub == "design":
            provider = flag_val("--provider") or "local-http"
            out_path = flag_val("--out")
            out_dir = flag_val("--out-dir")
            if provider == "local-http" and out_path:
                Path(out_path).write_bytes(b"RIFF-LOCAL-DESIGN")
                print(json.dumps({"path": str(Path(out_path).resolve()), "duration_s": 2.0, "sha256": "a" * 64}))
                sys.exit(0)
            if provider == "elevenlabs" and out_dir:
                d = Path(out_dir)
                if not d.is_dir():
                    sys.stderr.write(f"scenevoice voices: FAIL --out-dir does not exist: {d}\\n")
                    sys.exit(1)
                wav_bytes = b"RIFF-EL-PREVIEW-1"
                (d / "preview-1.wav").write_bytes(wav_bytes)
                manifest = {
                    "provider": "elevenlabs",
                    "design_prompt": flag_val("--prompt") or "warm narrator",
                    "transcript": "hello world",
                    "previews": [
                        {
                            "index": 1,
                            "file": "preview-1.wav",
                            "generated_voice_id": "gen-1",
                            "duration_s": 2.0,
                            "sha256": hashlib.sha256(wav_bytes).hexdigest(),
                        }
                    ],
                }
                (d / "design.json").write_text(json.dumps(manifest), encoding="utf-8")
                print(json.dumps({"dir": str(d.resolve()), **manifest}))
                sys.exit(0)
            print(json.dumps({"slug": "designed", "provider": provider, "elevenlabs": None}))
            sys.exit(0)
        if sub == "save-design":
            slug = argv[2]
            design_dir = Path(argv[3])
            manifest = json.loads((design_dir / "design.json").read_text(encoding="utf-8"))
            wav_bytes = (design_dir / manifest["previews"][0]["file"]).read_bytes()
            print(
                json.dumps(
                    {
                        "slug": slug,
                        "design_dir": str(design_dir),
                        "wav_sha256": hashlib.sha256(wav_bytes).hexdigest(),
                        "elevenlabs": {"voice_id": "el-saved-1", "ref_sha256": "b" * 64},
                    }
                )
            )
            sys.exit(0)
        if sub == "upload":
            slug = argv[2]
            print(json.dumps({"slug": slug, "elevenlabs": {"voice_id": "el-up-1", "ref_sha256": "c" * 64}}))
            sys.exit(0)
        if sub == "unlink":
            slug = argv[2]
            print(json.dumps({"slug": slug, "elevenlabs": None}))
            sys.exit(0)
        if sub == "remove":
            if "--help" in argv:
                print("usage: scenevoice voices remove [-h] slug")
                sys.exit(0)
            slug = argv[2]
            emit_progress("voices", f"removed {slug}")
            sys.exit(0)

    sys.stderr.write(f"unknown fake cli command: {argv}\\n")
    sys.exit(2)
    """
)


def _default_state(host_prefix: str) -> dict[str, Any]:
    return {
        "keys_status": {
            "path": f"{host_prefix}/secret-config/keys.env",
            "keys": {
                "OPENROUTER_API_KEY": {"saved": True},
                "DEEPGRAM_API_KEY": {"saved": False},
                "ELEVENLABS_API_KEY": {"saved": True},
            },
        },
        "tools_status": {
            "path": f"{host_prefix}/secret-config/tools.env",
            "tools": [
                {
                    "name": "scenevoice-local",
                    "available": True,
                    "path": f"{host_prefix}/venv/bin/scenevoice-local",
                    "message": f"ready at {host_prefix}/venv/bin/scenevoice-local",
                    "models": ["local-kokoro"],
                    "espeak_ready": True,
                    "asr_ready": True,
                    "custom_model": {
                        "path": f"{host_prefix}/models/custom-tts",
                        "label": "custom-tts",
                    },
                    "custom_error": None,
                },
                {
                    "name": "local-http",
                    "available": True,
                    "path": "http://127.0.0.1:8880",
                    "message": "configured",
                },
                {
                    "name": "local-http-asr",
                    "available": True,
                    "path": "http://127.0.0.1:8881",
                    "message": "configured",
                },
            ],
            "settings": [
                {
                    "name": "SCENEVOICE_LOCAL_TTS_MODEL",
                    "value": f"{host_prefix}/models/custom-tts",
                    "source": "tools.env",
                },
                {
                    "name": "SCENEVOICE_LOCAL_HTTP_URL",
                    "value": "http://127.0.0.1:8880",
                    "source": "tools.env",
                },
            ],
        },
        "synth_dry_run": {
            "command": "synth",
            "dry_run": True,
            "provider": "openrouter",
            "model": "google/gemini-3.8-flash-tts",
            "voice": "Leda",
            "mode": "full",
            "hosted": True,
            "requests": 1,
            "hosted_requests": 1,
            "total_scenes": 1,
            "target_scenes": [1],
            "characters": 12,
            "unsupported_markup": {},
            "notes": [],
        },
        "align_dry_run": {
            "command": "align",
            "dry_run": True,
            "aligner": None,
            "hosted": False,
            "hosted_requests": 0,
            "total_scenes": 1,
            "record_scenes": [1],
            "local_scenes": [],
            "hosted_scenes": [],
            "local_aligner": None,
            "notes": [],
        },
        "speak_dry_run": {
            "command": "speak",
            "dry_run": True,
            "provider": "local-kokoro",
            "model": "local-kokoro",
            "voice": "af_heart",
            "hosted": False,
            "requests": 1,
            "hosted_requests": 0,
            "characters": 5,
            "unsupported_markup": [],
            "notes": [],
        },
        "voices_list": [{"slug": "narrator", "name": "Narrator", "elevenlabs": None}],
        "voices_by_slug": {
            "narrator": {
                "slug": "narrator",
                "name": "Narrator",
                "sha256": "1" * 64,
                "elevenlabs": None,
            },
            "linked": {
                "slug": "linked",
                "name": "Linked",
                "sha256": "2" * 64,
                "elevenlabs": {"voice_id": "el-123", "ref_sha256": "2" * 64},
            },
        },
    }


class _Harness:
    def __init__(self, tmp_path: Path, state_overrides: dict[str, Any] | None = None) -> None:
        self.ws = Path(os.path.realpath(tmp_path / "workspace"))
        self.ws.mkdir(parents=True)
        self.cfg = Path(os.path.realpath(tmp_path / "cfg"))
        self.cfg.mkdir(parents=True)
        self.key_file = self.cfg / "keys.env"
        self.key_file.write_text("OPENROUTER_API_KEY=sk-test\n", encoding="utf-8")
        self.tools_file = self.cfg / "tools.env"
        self.tools_file.write_text("SCENEVOICE_LOCAL_HTTP_URL=http://127.0.0.1:8880\n", encoding="utf-8")

        self.cli_script = self.cfg / "fake_cli.py"
        self.cli_script.write_text(_FAKE_CLI_SOURCE, encoding="utf-8")
        self.state_file = self.cfg / "state.json"
        self.log_file = self.cfg / "calls.jsonl"
        self.state = _default_state(str(self.cfg))
        if state_overrides:
            self.state.update(state_overrides)
        self.save_state()

        env = {
            "PATH": os.environ.get("PATH", ""),
            "FAKE_CLI_STATE": str(self.state_file),
            "FAKE_CLI_LOG": str(self.log_file),
            "SCENEVOICE_KEYS_FILE": str(self.key_file),
            "SCENEVOICE_TOOLS_FILE": str(self.tools_file),
        }
        self.bundle: McpServerBundle = create_mcp_server(
            self.ws,
            key_file=self.key_file,
            tools_file=self.tools_file,
            environ=env,
            argv_prefix=[sys.executable, str(self.cli_script)],
        )

    def save_state(self) -> None:
        self.state_file.write_text(json.dumps(self.state), encoding="utf-8")

    def calls(self) -> list[dict[str, Any]]:
        if not self.log_file.exists():
            return []
        lines = [ln for ln in self.log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        return [json.loads(ln) for ln in lines]

    async def shutdown(self) -> None:
        await self.bundle.runner.shutdown()


def _parse_result(res: types.CallToolResult) -> dict[str, Any]:
    assert not res.is_error, f"expected tool success, got error: {_error_text(res)}"
    if res.structured_content is not None:
        return dict(res.structured_content)
    text = "".join(c.text for c in res.content if isinstance(c, types.TextContent))
    return json.loads(text)


def _error_text(res: types.CallToolResult) -> str:
    return "".join(c.text for c in res.content if isinstance(c, types.TextContent))


# ---------------------------------------------------------------------------
# 1. Tool inventory & ToolAnnotations (P0: no keys/tools mutators; accurate hints)
# ---------------------------------------------------------------------------


def test_p0_tool_inventory_and_annotations(tmp_path: Path) -> None:
    """P0 (key leak / paid call without confirm): exact 20-tool inventory, no keys/tools mutators, accurate ToolAnnotations."""

    async def run() -> None:
        h = _Harness(tmp_path)
        try:
            async with Client(h.bundle.server) as client:
                listed = await client.list_tools()
                by_name = {t.name: t for t in listed.tools}

                expected_ro = {
                    "keys_status",
                    "tools_status",
                    "tools_check",
                    "voices_list",
                    "voices_show",
                    "workspace_list",
                    "workspace_read_text",
                }
                expected_local_write = {
                    "workspace_write_script",
                    "plan",
                    "pack",
                    "voices_add",
                }
                expected_open_world = {
                    "synth",
                    "speak",
                    "align",
                    "beats",
                    "voices_design",
                    "voices_save_design",
                    "voices_upload",
                    "voices_unlink",
                    "voices_remove",
                }
                expected_all = expected_ro | expected_local_write | expected_open_world
                assert set(by_name) == expected_all
                for forbidden in ("keys_set", "keys_remove", "tools_set", "tools_remove"):
                    assert forbidden not in by_name

                for name in expected_ro:
                    ann = by_name[name].annotations
                    assert ann is not None and ann.read_only_hint is True and ann.open_world_hint is False, name
                for name in expected_local_write:
                    ann = by_name[name].annotations
                    assert ann is not None and ann.read_only_hint is False and ann.open_world_hint is False, name
                assert by_name["workspace_write_script"].annotations is not None
                assert by_name["workspace_write_script"].annotations.destructive_hint is True
                for name in expected_open_world:
                    ann = by_name[name].annotations
                    assert ann is not None and ann.read_only_hint is False and ann.open_world_hint is True, name
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 2. Host-path normalization & scrubbing (P0: key leak / host path leak)
# ---------------------------------------------------------------------------


def test_p0_host_path_scrubbing_and_normalization(tmp_path: Path) -> None:
    """P0 (key leak): keys_status/tools_status/tools_check scrub host paths while keeping loopback URLs; errors scrub host paths."""

    async def run() -> None:
        h = _Harness(tmp_path)
        (h.ws / "ep1.md").write_text("# Scene 1\nHello.\n", encoding="utf-8")
        try:
            async with Client(h.bundle.server) as client:
                ks = _parse_result(await client.call_tool("keys_status", {}))
                assert "path" not in ks
                assert str(h.cfg) not in json.dumps(ks)
                assert ks["keys"]["OPENROUTER_API_KEY"]["saved"] is True

                ts = _parse_result(await client.call_tool("tools_status", {}))
                raw_ts = json.dumps(ts)
                assert "path" not in ts
                assert str(h.cfg) not in raw_ts
                tools_by_name = {t["name"]: t for t in ts["tools"]}
                assert tools_by_name["local-http"]["path"] == "http://127.0.0.1:8880"
                assert tools_by_name["local-http-asr"]["path"] == "http://127.0.0.1:8881"
                assert tools_by_name["scenevoice-local"].get("path") is None
                assert "path" not in (tools_by_name["scenevoice-local"].get("custom_model") or {})
                settings_by_name = {s["name"]: s for s in ts["settings"]}
                assert settings_by_name["SCENEVOICE_LOCAL_TTS_MODEL"]["value"] is None
                assert settings_by_name["SCENEVOICE_LOCAL_HTTP_URL"]["value"] == "http://127.0.0.1:8880"

                tc = _parse_result(await client.call_tool("tools_check", {"tool": "local-http"}))
                assert str(h.cfg) not in json.dumps(tc)

                # CLI error containing launch_dir path must be scrubbed
                h.state["plan_fail_with_host_path"] = True
                h.save_state()
                err_res = await client.call_tool("plan", {"script_path": "ep1.md"})
                assert err_res.is_error is True
                msg = _error_text(err_res)
                assert str(h.bundle.runner.launch_dir) not in msg
                assert str(h.ws) not in msg
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 3. One-step free/local tools, verified-byte delivery, & uniform --flag=VALUE
# ---------------------------------------------------------------------------


def test_p1_free_local_tools_envelopes_and_flag_escaping(tmp_path: Path) -> None:
    """P1 (CLI contract / verified-byte delivery): plan, pack, voices_add, speak(free), voices_design(local-http), voices_remove(local) work one-step with --flag=VALUE and normalized envelopes."""

    async def run() -> None:
        h = _Harness(tmp_path)
        (h.ws / "ep1.md").write_text("# Scene 1\nHello world.\n", encoding="utf-8")
        (h.ws / "ref.wav").write_bytes(b"RIFF-REF-WAV")
        pack_dir = h.ws / "out_pack"
        (pack_dir / "audio").mkdir(parents=True)
        (pack_dir / "audio" / "001.wav").write_bytes(b"RIFF-001")
        try:
            async with Client(h.bundle.server) as client:
                # workspace_write_script -> workspace_read_text -> workspace_list
                wr = _parse_result(
                    await client.call_tool(
                        "workspace_write_script",
                        {"rel_path": "scripts/s1.md", "content": "# Scene 1\nHi.\n"},
                    )
                )
                assert wr["path"] == "scripts/s1.md"
                rd = _parse_result(await client.call_tool("workspace_read_text", {"rel_path": "scripts/s1.md"}))
                assert rd["content"] == "# Scene 1\nHi.\n"
                wl = _parse_result(await client.call_tool("workspace_list", {"rel_dir": "scripts"}))
                assert wl["files"] == ["scripts/s1.md"]

                # plan with optional .json out_plan_path (and rejects non-.json)
                bad_plan = await client.call_tool("plan", {"script_path": "ep1.md", "out_plan_path": "plan.txt"})
                assert bad_plan.is_error is True
                pl = _parse_result(await client.call_tool("plan", {"script_path": "ep1.md", "out_plan_path": "plan.json"}))
                assert pl["ok"] is True and pl["out_plan_path"] == "plan.json"
                assert (h.ws / "plan.json").is_file()

                # pack feeds verified plan_bytes on stdin (omitting plan positional arg)
                pk = _parse_result(await client.call_tool("pack", {"plan_path": "plan.json", "pack_dir": "out_pack"}))
                assert pk["ok"] is True and pk["command"] == "pack" and pk["dir"] == "out_pack"
                assert pk["notes"] == ["manifest written"]
                pack_call = [c for c in h.calls() if c["argv"][0] == "pack"][-1]
                assert pack_call["stdin"] == (h.ws / "plan.json").read_text(encoding="utf-8")
                assert "plan.json" not in " ".join(pack_call["argv"])

                # speak (free local model) uses stdin + positional "-" + --flag=VALUE for leading "-" values
                sp = _parse_result(
                    await client.call_tool(
                        "speak",
                        {
                            "text": "-dash-text",
                            "out_path": "clips/c1.wav",
                            "voice": "-weird-voice",
                            "model": "local-kokoro",
                            "instruction": "-whisper softly",
                        },
                    )
                )
                assert sp["ok"] is True and sp["command"] == "speak" and sp["out_path"] == "clips/c1.wav"
                assert (h.ws / "clips" / "c1.wav").read_bytes() == b"RIFF-FAKE-SPEAK--dash-text"
                speak_call = [c for c in h.calls() if c["argv"][0] == "speak" and "--dry-run" not in c["argv"]][-1]
                assert "-" in speak_call["argv"]
                assert "--instruction=-whisper softly" in speak_call["argv"]
                assert "--voice=-weird-voice" in speak_call["argv"]
                assert speak_call["stdin"] == "-dash-text"

                # voices_add stages wav in launch_dir and uses --flag=VALUE
                va = _parse_result(
                    await client.call_tool(
                        "voices_add",
                        {"slug": "my-voice", "wav_path": "ref.wav", "name": "-My Name", "transcript": "-Hi"},
                    )
                )
                assert va["slug"] == "my-voice"
                add_call = [c for c in h.calls() if c["argv"][:2] == ["voices", "add"]][-1]
                assert "--name=-My Name" in add_call["argv"]
                assert "--transcript=-Hi" in add_call["argv"]
                assert str(h.ws) not in add_call["argv"][3]

                # voices_design(local-http) with --out commits atomically & normalizes path
                vd = _parse_result(
                    await client.call_tool(
                        "voices_design",
                        {"provider": "local-http", "prompt": "-calm tone", "out_path": "previews/p1.wav"},
                    )
                )
                assert vd["path"] == "previews/p1.wav"
                assert (h.ws / "previews" / "p1.wav").read_bytes() == b"RIFF-LOCAL-DESIGN"

                # voices_remove(delete_remote=False) returns structured envelope
                vr = _parse_result(await client.call_tool("voices_remove", {"slug": "narrator", "delete_remote": False}))
                assert vr == {"ok": True, "slug": "narrator", "deleted_remote": False}

                # launch_dir must have no leftover staged req-* directories
                assert list(h.bundle.runner.launch_dir.glob("req-*")) == []
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 4. dry_run=True normalization & pre-spawn symlink tree rejection (0 spawns)
# ---------------------------------------------------------------------------


def test_p0_dry_run_normalizes_paths_and_rejects_symlink_before_first_spawn(tmp_path: Path) -> None:
    """P0 (read outside workspace): pre-spawn verify_dir_tree_safe rejects symlinked synth_record.json with 0 child spawns on align dry_run=True and dry_run=False."""

    async def run() -> None:
        h = _Harness(tmp_path)
        (h.ws / "plan.json").write_text('{"scenes":[{"ordinal":1,"body":"hi"}]}', encoding="utf-8")
        outside = tmp_path / "outside.json"
        outside.write_text('{"secret":true}', encoding="utf-8")
        pack_dir = h.ws / "pack1"
        pack_dir.mkdir()
        (pack_dir / "synth_record.json").symlink_to(outside)

        try:
            async with Client(h.bundle.server) as client:
                r_dry = await client.call_tool("align", {"plan_path": "plan.json", "pack_dir": "pack1", "dry_run": True})
                assert r_dry.is_error is True
                assert h.calls() == []

                r_real = await client.call_tool("align", {"plan_path": "plan.json", "pack_dir": "pack1", "dry_run": False})
                assert r_real.is_error is True
                assert h.calls() == []

                # Positive control: clean pack_dir succeeds on dry_run=True and returns workspace-relative dir
                clean_dir = h.ws / "pack_clean"
                clean_dir.mkdir()
                ok_dry = _parse_result(
                    await client.call_tool("align", {"plan_path": "plan.json", "pack_dir": "pack_clean", "dry_run": True})
                )
                assert ok_dry["dry_run"] is True and ok_dry["dir"] == "pack_clean"
                assert len(h.calls()) == 1
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 5. Offline preflight rejections BEFORE confirmation (no elicitation, no token)
# ---------------------------------------------------------------------------


def test_p0_offline_preflight_rejects_before_confirmation(tmp_path: Path) -> None:
    """P0 (paid call without confirm): beats(existing out), voices_upload(linked), voices_unlink/remove(unlinked) fail before confirmation."""

    async def run() -> None:
        h = _Harness(tmp_path)
        (h.ws / "ep1.md").write_text("# Scene 1\nHi.\n", encoding="utf-8")
        (h.ws / "beats.json").write_text("existing", encoding="utf-8")
        elicit_count = 0

        async def elicit_cb(_ctx: Any, _params: Any) -> types.ElicitResult:
            nonlocal elicit_count
            elicit_count += 1
            return types.ElicitResult(action="accept", content={"confirm": True})

        try:
            async with Client(h.bundle.server, mode="legacy", elicitation_callback=elicit_cb) as client:
                r1 = await client.call_tool(
                    "beats",
                    {"script_path": "ep1.md", "out_path": "beats.json", "model": "openai/gpt-4o-mini"},
                )
                assert r1.is_error is True and "already exists" in _error_text(r1).lower()

                r2 = await client.call_tool("voices_upload", {"slug": "linked"})
                assert r2.is_error is True and "already linked" in _error_text(r2).lower()

                r3 = await client.call_tool("voices_unlink", {"slug": "narrator", "delete_remote": True})
                assert r3.is_error is True and "not linked" in _error_text(r3).lower()

                r4 = await client.call_tool("voices_remove", {"slug": "narrator", "delete_remote": True})
                assert r4.is_error is True and "not linked" in _error_text(r4).lower()

                assert elicit_count == 0
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 6. Hosted confirmation gate: elicitation accept/decline + confirm_token fallback
# ---------------------------------------------------------------------------


def test_p0_hosted_synth_elicitation_and_token_fallback(tmp_path: Path) -> None:
    """P0 (paid call without confirm): hosted synth gates via elicitation (decline aborts without token) and confirm_token fallback (executes once)."""

    async def run() -> None:
        h = _Harness(tmp_path)
        (h.ws / "plan.json").write_text('{"scenes":[{"ordinal":1,"body":"hi"}]}', encoding="utf-8")
        synth_args = {
            "plan_path": "plan.json",
            "out_dir": "out",
            "voice": "Leda",
            "model": "google/gemini-3.8-flash-tts",
        }
        try:
            # Decline via elicitation -> aborted, zero real synth spawns, no token minted
            async def decline_cb(_ctx: Any, _params: Any) -> types.ElicitResult:
                return types.ElicitResult(action="decline")

            async with Client(h.bundle.server, mode="legacy", elicitation_callback=decline_cb) as client:
                r_dec = await client.call_tool("synth", synth_args)
                assert r_dec.is_error is True
                assert [c for c in h.calls() if c["argv"][0] == "synth" and "--dry-run" not in c["argv"]] == []

            # No elicitation capability -> mints confirm_token, retry executes once, reuse fails
            async with Client(h.bundle.server) as client:
                r_tok = _parse_result(await client.call_tool("synth", synth_args))
                assert r_tok["status"] == "confirmation_required"
                assert isinstance(r_tok.get("message"), str) and "confirm_token" in r_tok["message"]
                token = r_tok["confirm_token"]
                assert isinstance(token, str) and len(token) >= 16

                r_ok = _parse_result(await client.call_tool("synth", {**synth_args, "confirm_token": token}))
                assert r_ok["ok"] is True and r_ok["out_dir"] == "out"
                real_synths = [c for c in h.calls() if c["argv"][0] == "synth" and "--dry-run" not in c["argv"]]
                assert len(real_synths) == 1

                r_reuse = await client.call_tool("synth", {**synth_args, "confirm_token": token})
                assert r_reuse.is_error is True
                real_synths_after = [c for c in h.calls() if c["argv"][0] == "synth" and "--dry-run" not in c["argv"]]
                assert len(real_synths_after) == 1

            # Accept via elicitation -> executes directly
            async def accept_cb(_ctx: Any, _params: Any) -> types.ElicitResult:
                return types.ElicitResult(action="accept", content={"confirm": True})

            async with Client(h.bundle.server, mode="legacy", elicitation_callback=accept_cb) as client:
                r_acc = _parse_result(await client.call_tool("synth", synth_args))
                assert r_acc["ok"] is True
                real_synths_final = [c for c in h.calls() if c["argv"][0] == "synth" and "--dry-run" not in c["argv"]]
                assert len(real_synths_final) == 2
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 7. Under-lock TOCTOU input-SHA-256 re-verification & scope expansion abort
# ---------------------------------------------------------------------------


def test_p0_under_lock_toctou_aborts_on_file_or_scope_drift(tmp_path: Path) -> None:
    """P0 (paid call without confirm): modifying plan/script/design_dir or expanding dry-run scope before lock acquisition aborts with 0 paid calls."""

    async def run() -> None:
        h = _Harness(tmp_path)
        (h.ws / "plan.json").write_text('{"scenes":[{"ordinal":1,"body":"v1"}]}', encoding="utf-8")
        (h.ws / "ep1.md").write_text("# Scene 1\nOriginal.\n", encoding="utf-8")
        try:
            async with Client(h.bundle.server) as client:
                # 1) Plan file modified after token issued -> TOCTOU mismatch aborts with 0 real synth calls
                s_args = {
                    "plan_path": "plan.json",
                    "out_dir": "out",
                    "voice": "Leda",
                    "model": "google/gemini-3.8-flash-tts",
                }
                tok = _parse_result(await client.call_tool("synth", s_args))["confirm_token"]
                (h.ws / "plan.json").write_text('{"scenes":[{"ordinal":1,"body":"TAMPERED"}]}', encoding="utf-8")
                r_tampered = await client.call_tool("synth", {**s_args, "confirm_token": tok})
                assert r_tampered.is_error is True
                assert [c for c in h.calls() if c["argv"][0] == "synth" and "--dry-run" not in c["argv"]] == []

                # 2) Dry-run scope expands under lock (hosted_requests 1 -> 3) -> aborts with 0 real synth calls
                h.state["synth_dry_run_seq"] = [
                    {**h.state["synth_dry_run"], "hosted_requests": 1, "target_scenes": [1]},
                    {**h.state["synth_dry_run"], "hosted_requests": 1, "target_scenes": [1]},
                    {**h.state["synth_dry_run"], "hosted_requests": 3, "target_scenes": [1, 2, 3]},
                ]
                h.state["synth_dry_run_idx"] = 0
                h.save_state()
                tok_scope = _parse_result(await client.call_tool("synth", s_args))["confirm_token"]
                r_scope = await client.call_tool("synth", {**s_args, "confirm_token": tok_scope})
                assert r_scope.is_error is True
                assert [c for c in h.calls() if c["argv"][0] == "synth" and "--dry-run" not in c["argv"]] == []

                # 3) beats script modified after token issued -> aborts with 0 beats calls
                b_args = {"script_path": "ep1.md", "out_path": "ep1.beats.json", "model": "openai/gpt-4o-mini"}
                b_tok = _parse_result(await client.call_tool("beats", b_args))["confirm_token"]
                (h.ws / "ep1.md").write_text("# Scene 1\nChanged.\n", encoding="utf-8")
                r_b = await client.call_tool("beats", {**b_args, "confirm_token": b_tok})
                assert r_b.is_error is True
                assert [c for c in h.calls() if c["argv"][0] == "beats"] == []

            # 4) Plan modified DURING elicitation accept -> confirm_hosted_call approves, under-lock TOCTOU catches drift
            h.state.pop("synth_dry_run_seq", None)
            h.save_state()

            async def mutate_on_accept(_ctx: Any, _params: Any) -> types.ElicitResult:
                (h.ws / "plan.json").write_text('{"scenes":[{"ordinal":1,"body":"MUTATED-MID-ELICIT"}]}', encoding="utf-8")
                return types.ElicitResult(action="accept", content={"confirm": True})

            async with Client(h.bundle.server, mode="legacy", elicitation_callback=mutate_on_accept) as el_client:
                r_mid = await el_client.call_tool("synth", s_args)
                assert r_mid.is_error is True and "changed after confirmation" in _error_text(r_mid).lower()
                assert [c for c in h.calls() if c["argv"][0] == "synth" and "--dry-run" not in c["argv"]] == []
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 8. Under-lock --dry-run re-check on initially-free queued align
# ---------------------------------------------------------------------------


def test_p0_queued_free_align_fails_closed_when_concurrent_synth_flips_to_hosted(tmp_path: Path) -> None:
    """P0 (paid call without confirm): queued align initially free (hosted=False) fails closed into confirmation gate after concurrent synth flips synth_record.json to hosted."""

    async def run() -> None:
        h = _Harness(
            tmp_path,
            state_overrides={
                "align_dry_run_follows_record": True,
                "synth_dry_run": {
                    "command": "synth",
                    "dry_run": True,
                    "provider": "local-kokoro",
                    "model": "local-kokoro",
                    "voice": "af_heart",
                    "mode": "full",
                    "hosted": False,
                    "requests": 1,
                    "hosted_requests": 0,
                    "total_scenes": 1,
                    "target_scenes": [1],
                    "characters": 12,
                    "unsupported_markup": {},
                    "notes": [],
                },
                "synth_sleep": 0.25,
                "synth_write_record_on_run": {"needs_hosted": True},
            },
        )
        (h.ws / "plan.json").write_text('{"scenes":[{"ordinal":1,"body":"hi"}]}', encoding="utf-8")
        pack_dir = h.ws / "pack1"
        pack_dir.mkdir()
        (pack_dir / "synth_record.json").write_text(json.dumps({"needs_hosted": False}), encoding="utf-8")

        try:
            async with Client(h.bundle.server) as client:
                synth_task = asyncio.create_task(
                    client.call_tool(
                        "synth",
                        {
                            "plan_path": "plan.json",
                            "out_dir": "pack1",
                            "voice": "af_heart",
                            "model": "local-kokoro",
                        },
                    )
                )
                # Let synth acquire mutating_lock and start sleeping
                await asyncio.sleep(0.08)
                align_res = _parse_result(
                    await client.call_tool("align", {"plan_path": "plan.json", "pack_dir": "pack1"})
                )
                synth_res = _parse_result(await synth_task)
                assert synth_res["ok"] is True
                assert align_res["status"] == "confirmation_required"
                assert isinstance(align_res.get("message"), str) and "confirm_token" in align_res["message"]
                assert isinstance(align_res["confirm_token"], str)
                # Zero real align calls were spawned!
                assert [c for c in h.calls() if c["argv"][0] == "align" and "--dry-run" not in c["argv"]] == []
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 9. voices_design(elevenlabs) -> voices_save_design chaining + staged mini-dir
# ---------------------------------------------------------------------------


def test_p0_voices_design_elevenlabs_and_save_design_verified_staging(tmp_path: Path) -> None:
    """P0 (paid call without confirm / read outside workspace): voices_design(elevenlabs) normalizes dir; voices_save_design stages verified bytes in launch_dir and catches drift."""

    async def run() -> None:
        h = _Harness(tmp_path)
        (h.ws / "designs" / "d1").mkdir(parents=True)
        try:
            async with Client(h.bundle.server) as client:
                d_args = {"provider": "elevenlabs", "prompt": "warm baritone narrator", "out_dir": "designs/d1"}
                tok1 = _parse_result(await client.call_tool("voices_design", d_args))["confirm_token"]
                designed = _parse_result(await client.call_tool("voices_design", {**d_args, "confirm_token": tok1}))
                assert designed["dir"] == "designs/d1"

                # Chain directly into voices_save_design
                sd_args = {"slug": "warm-host", "design_dir": designed["dir"], "pick": 1}
                tok2 = _parse_result(await client.call_tool("voices_save_design", sd_args))["confirm_token"]
                saved = _parse_result(await client.call_tool("voices_save_design", {**sd_args, "confirm_token": tok2}))
                assert saved["slug"] == "warm-host"
                # CLI received staged mini-dir inside launch_dir, never workspace dir
                assert str(h.ws) not in saved["design_dir"]
                assert list(h.bundle.runner.launch_dir.glob("req-*")) == []

                # Drift check: modifying preview WAV after token mint aborts with 0 save-design calls
                calls_before = len([c for c in h.calls() if c["argv"][:2] == ["voices", "save-design"]])
                tok3 = _parse_result(await client.call_tool("voices_save_design", sd_args))["confirm_token"]
                (h.ws / "designs" / "d1" / "preview-1.wav").write_bytes(b"RIFF-TAMPERED")
                r_drift = await client.call_tool("voices_save_design", {**sd_args, "confirm_token": tok3})
                assert r_drift.is_error is True
                calls_after = len([c for c in h.calls() if c["argv"][:2] == ["voices", "save-design"]])
                assert calls_after == calls_before
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 10. beats raw-error-output commit on exit 1 + workspace escape rejections
# ---------------------------------------------------------------------------


def test_p0_beats_raw_error_preserved_and_workspace_escapes_rejected(tmp_path: Path) -> None:
    """P0 (write outside workspace / beats contract): beats preserves raw-error output on exit 1 via exclusive commit; path escapes rejected across tools."""

    async def run() -> None:
        h = _Harness(tmp_path, state_overrides={"beats_raw_fail": True})
        (h.ws / "ep1.md").write_text("# Scene 1\nHi.\n", encoding="utf-8")
        try:
            async with Client(h.bundle.server) as client:
                b_args = {"script_path": "ep1.md", "out_path": "out/ep1.beats.json", "model": "openai/gpt-4o-mini"}
                tok = _parse_result(await client.call_tool("beats", b_args))["confirm_token"]
                r_fail = await client.call_tool("beats", {**b_args, "confirm_token": tok})
                assert r_fail.is_error is True
                # Raw error output written by CLI was committed atomically to workspace
                assert (h.ws / "out" / "ep1.beats.json").read_text(encoding="utf-8").startswith("RAW-BROKEN-JSON:")

                # Workspace escape rejections
                for bad_path in ("../escape.md", "/abs/path.md"):
                    r_esc = await client.call_tool("workspace_read_text", {"rel_path": bad_path})
                    assert r_esc.is_error is True
                    r_w = await client.call_tool("workspace_write_script", {"rel_path": bad_path, "content": "x"})
                    assert r_w.is_error is True
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 11. Fix Round 1: P1 #1 — Scrub --dry-run notes across synth, speak, align
# ---------------------------------------------------------------------------


def test_p1_dry_run_and_confirmation_summary_scrub_host_paths_in_notes(tmp_path: Path) -> None:
    """P1 (key leak / host path leak): --dry-run and confirmation_required.summary scrub key_file/workspace paths from notes on synth, speak, align."""

    async def run() -> None:
        h = _Harness(tmp_path)
        (h.ws / "plan.json").write_text('{"scenes":[{"ordinal":1,"body":"hi"}]}', encoding="utf-8")
        (h.ws / "pack1").mkdir()
        raw_note = f"key file {h.key_file} can be read by other users; run chmod 600 {h.key_file}"
        h.state["synth_dry_run"]["notes"] = [raw_note]
        h.state["speak_dry_run"]["notes"] = [raw_note]
        h.state["align_dry_run"]["notes"] = [raw_note]
        h.save_state()

        try:
            async with Client(h.bundle.server) as client:
                s_dry = _parse_result(
                    await client.call_tool(
                        "synth",
                        {
                            "plan_path": "plan.json",
                            "out_dir": "out",
                            "voice": "Leda",
                            "model": "google/gemini-3.8-flash-tts",
                            "dry_run": True,
                        },
                    )
                )
                assert str(h.key_file) not in json.dumps(s_dry["notes"])

                s_conf = _parse_result(
                    await client.call_tool(
                        "synth",
                        {
                            "plan_path": "plan.json",
                            "out_dir": "out",
                            "voice": "Leda",
                            "model": "google/gemini-3.8-flash-tts",
                        },
                    )
                )
                assert s_conf["status"] == "confirmation_required"
                assert isinstance(s_conf.get("message"), str) and s_conf["message"]
                assert str(h.key_file) not in s_conf["message"]
                assert str(h.key_file) not in json.dumps(s_conf["summary"]["notes"])

                sp_dry = _parse_result(
                    await client.call_tool(
                        "speak",
                        {
                            "text": "hello",
                            "out_path": "c.wav",
                            "voice": "af_heart",
                            "model": "local-kokoro",
                            "dry_run": True,
                        },
                    )
                )
                assert str(h.key_file) not in json.dumps(sp_dry["notes"])

                al_dry = _parse_result(
                    await client.call_tool(
                        "align",
                        {"plan_path": "plan.json", "pack_dir": "pack1", "dry_run": True},
                    )
                )
                assert str(h.key_file) not in json.dumps(al_dry["notes"])
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 12. Fix Round 1: P1 #2 — Uncaught OSError scrubbing (NotADirectoryError / design.json collision)
# ---------------------------------------------------------------------------


def test_p1_oserror_paths_and_design_json_collision_scrubbed(tmp_path: Path) -> None:
    """P1 (host path leak): regular-file ancestor paths and design.json preview filename collision raise scrubbed ToolError with zero host path leakage."""

    async def run() -> None:
        h = _Harness(tmp_path)
        (h.ws / "ep1.md").write_text("# Scene 1\nHi.\n", encoding="utf-8")
        (h.ws / "plan.json").write_text('{"scenes":[{"ordinal":1,"body":"hi"}]}', encoding="utf-8")
        bad_design = h.ws / "bad_design"
        bad_design.mkdir()
        (bad_design / "design.json").write_text(
            json.dumps(
                {
                    "provider": "elevenlabs",
                    "design_prompt": "warm narrator voice",
                    "transcript": "hello",
                    "previews": [
                        {
                            "index": 1,
                            "file": "design.json",
                            "generated_voice_id": "gen-1",
                            "duration_s": 2.0,
                            "sha256": "a" * 64,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

        try:
            async with Client(h.bundle.server) as client:
                r_synth = await client.call_tool(
                    "synth",
                    {
                        "plan_path": "plan.json",
                        "out_dir": "ep1.md/sub",
                        "voice": "Leda",
                        "model": "google/gemini-3.8-flash-tts",
                        "dry_run": True,
                    },
                )
                assert r_synth.is_error is True
                s_msg = _error_text(r_synth)
                assert str(h.ws) not in s_msg and "unexpected" not in s_msg.lower()
                assert "error executing tool synth:" in s_msg.lower()

                r_beats = await client.call_tool(
                    "beats",
                    {
                        "script_path": "ep1.md",
                        "out_path": "ep1.md/beats.json",
                        "model": "openai/gpt-4o-mini",
                    },
                )
                assert r_beats.is_error is True
                b_msg = _error_text(r_beats)
                assert str(h.ws) not in b_msg and "error executing tool beats:" in b_msg.lower()

                r_sd = await client.call_tool(
                    "voices_save_design",
                    {"slug": "host", "design_dir": "bad_design", "pick": 1},
                )
                assert r_sd.is_error is True
                sd_msg = _error_text(r_sd)
                assert str(h.ws) not in sd_msg
                assert str(h.bundle.runner.launch_dir) not in sd_msg
                assert "invalid preview filename" in sd_msg.lower()
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 13. Fix Round 1: P1 #3 — voices_design real CLI contract alignment
# ---------------------------------------------------------------------------


def test_p1_voices_design_contract_rejects_missing_out_dir_and_incompatible_flags(tmp_path: Path) -> None:
    """P1 (CLI contract / paid call without confirm): voices_design rejects absent elevenlabs out_dir before confirmation and rejects incompatible flags with 0 spawns."""

    async def run() -> None:
        h = _Harness(tmp_path)
        elicit_count = 0

        async def elicit_cb(_ctx: Any, _params: Any) -> types.ElicitResult:
            nonlocal elicit_count
            elicit_count += 1
            return types.ElicitResult(action="accept", content={"confirm": True})

        try:
            async with Client(h.bundle.server, mode="legacy", elicitation_callback=elicit_cb) as client:
                # Absent out_dir under elevenlabs rejected before confirmation
                r_absent = await client.call_tool(
                    "voices_design",
                    {"provider": "elevenlabs", "prompt": "warm narrator", "out_dir": "designs/missing"},
                )
                assert r_absent.is_error is True
                assert "does not exist" in _error_text(r_absent).lower()
                assert elicit_count == 0

                # Incompatible options under local-http -> 0 spawns
                for bad_args in (
                    {"provider": "local-http", "prompt": "warm", "out_dir": "d1"},
                    {"provider": "local-http", "prompt": "warm", "slug": "s1", "save_remote": True},
                    {"provider": "local-http", "prompt": "warm", "slug": "s1", "out_path": "p.wav"},
                    {"provider": "local-http", "prompt": "warm"},
                    {"provider": "local-http", "prompt": "warm", "out_path": "p.wav", "name": "N"},
                    {"provider": "local-http", "prompt": "warm", "out_path": "p.wav", "force": True},
                ):
                    r = await client.call_tool("voices_design", bad_args)
                    assert r.is_error is True, bad_args

                # Incompatible options under elevenlabs -> 0 spawns, 0 elicitations
                (h.ws / "d_ok").mkdir()
                for bad_args in (
                    {"provider": "elevenlabs", "prompt": "warm", "out_path": "p.wav"},
                    {"provider": "elevenlabs", "prompt": "warm", "slug": "s1", "out_dir": "d_ok"},
                    {"provider": "elevenlabs", "prompt": "warm"},
                    {"provider": "elevenlabs", "prompt": "warm", "out_dir": "d_ok", "save_remote": True},
                ):
                    r = await client.call_tool("voices_design", bad_args)
                    assert r.is_error is True, bad_args

                assert elicit_count == 0
                assert [c for c in h.calls() if c["argv"][:2] == ["voices", "design"]] == []
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 14. Fix Round 1: P1 #4 — Reject leading-"-" / blank positional slug
# ---------------------------------------------------------------------------


def test_p1_voices_tools_reject_leading_dash_and_blank_slug(tmp_path: Path) -> None:
    """P1 (CLI option injection): voices_remove(slug='--help') and voices_show(slug='--help') fail cleanly with ToolError and 0 CLI spawns."""

    async def run() -> None:
        h = _Harness(tmp_path)
        try:
            async with Client(h.bundle.server) as client:
                r_rem = await client.call_tool("voices_remove", {"slug": "--help", "delete_remote": False})
                assert r_rem.is_error is True
                assert "slug" in _error_text(r_rem).lower()

                r_show = await client.call_tool("voices_show", {"slug": "--help"})
                assert r_show.is_error is True
                assert "slug" in _error_text(r_show).lower()

                r_blank = await client.call_tool("voices_show", {"slug": "   "})
                assert r_blank.is_error is True
                assert "slug" in _error_text(r_blank).lower()

                assert h.calls() == []
        finally:
            await h.shutdown()

    asyncio.run(run())


# ---------------------------------------------------------------------------
# 15. Final Review Fix Wave: P1 — Reject non-regular/hard-linked out_path before spawn
# ---------------------------------------------------------------------------


def test_p1_speak_and_local_design_reject_non_regular_out_path_before_spawn(tmp_path: Path) -> None:
    """P1 (quota waste / non-regular target): speak and voices_design(local-http) reject existing directory or hard-linked out_path offline before dry-run, confirmation, or spawn."""

    async def run() -> None:
        h = _Harness(
            tmp_path,
            state_overrides={
                "speak_dry_run": {
                    "command": "speak",
                    "dry_run": True,
                    "provider": "openrouter",
                    "model": "google/gemini-3.8-flash-tts",
                    "voice": "Leda",
                    "hosted": True,
                    "requests": 1,
                    "hosted_requests": 1,
                    "characters": 5,
                    "unsupported_markup": [],
                    "notes": [],
                },
            },
        )
        (h.ws / "existing_dir").mkdir()
        orig = h.ws / "orig.wav"
        orig.write_bytes(b"RIFF-ORIG")
        os.link(orig, h.ws / "hardlink.wav")

        elicit_count = 0

        async def elicit_cb(_ctx: Any, _params: Any) -> types.ElicitResult:
            nonlocal elicit_count
            elicit_count += 1
            return types.ElicitResult(action="accept", content={"confirm": True})

        try:
            async with Client(h.bundle.server, mode="legacy", elicitation_callback=elicit_cb) as client:
                r_dry = await client.call_tool(
                    "speak",
                    {
                        "text": "hello",
                        "out_path": "existing_dir",
                        "voice": "Leda",
                        "model": "google/gemini-3.8-flash-tts",
                        "dry_run": True,
                    },
                )
                assert r_dry.is_error is True
                assert h.calls() == []

                r_dir = await client.call_tool(
                    "speak",
                    {
                        "text": "hello",
                        "out_path": "existing_dir",
                        "voice": "Leda",
                        "model": "google/gemini-3.8-flash-tts",
                        "dry_run": False,
                    },
                )
                assert r_dir.is_error is True
                assert elicit_count == 0
                assert h.calls() == []

                r_link = await client.call_tool(
                    "speak",
                    {
                        "text": "hello",
                        "out_path": "hardlink.wav",
                        "voice": "Leda",
                        "model": "google/gemini-3.8-flash-tts",
                        "dry_run": False,
                    },
                )
                assert r_link.is_error is True
                assert elicit_count == 0
                assert h.calls() == []

                r_design = await client.call_tool(
                    "voices_design",
                    {
                        "provider": "local-http",
                        "prompt": "warm narrator",
                        "out_path": "existing_dir",
                    },
                )
                assert r_design.is_error is True
                assert elicit_count == 0
                assert h.calls() == []
        finally:
            await h.shutdown()

    asyncio.run(run())


def test_p1_enum_cli_flags_use_equals_form_against_leading_dash_values(tmp_path: Path) -> None:
    """P1 (CLI argument injection): enum flags pass --flag=VALUE as a single argv token so leading-dash values are not misparsed."""

    async def run() -> None:
        h = _Harness(tmp_path)
        (h.ws / "plan.json").write_text('{"scenes":[{"ordinal":1,"body":"hi"}]}', encoding="utf-8")
        (h.ws / "pack1").mkdir()
        (h.ws / "ref.wav").write_bytes(b"RIFF-WAV")
        h.state["align_dry_run"] = {
            "command": "align",
            "dry_run": True,
            "aligner": "--help",
            "hosted": False,
            "hosted_requests": 0,
            "total_scenes": 1,
            "record_scenes": [1],
            "local_scenes": [],
            "hosted_scenes": [],
            "local_aligner": None,
            "notes": [],
        }
        h.save_state()

        try:
            async with Client(h.bundle.server) as client:
                await client.call_tool("pack", {"plan_path": "plan.json", "pack_dir": "pack1", "editor": "--help"})
                await client.call_tool("tools_check", {"tool": "--help"})
                await client.call_tool("align", {"plan_path": "plan.json", "pack_dir": "pack1", "aligner": "--help", "dry_run": True})
                await client.call_tool("voices_add", {"slug": "v1", "wav_path": "ref.wav", "source": "--help"})
                await client.call_tool("voices_unlink", {"slug": "v1", "provider": "--help", "delete_remote": False})

            calls = h.calls()
            for c in calls:
                assert "--help" not in c["argv"], f"standalone --help leaked into argv: {c['argv']}"
            joined = [c["argv"] for c in calls]
            assert any("--editor=--help" in argv for argv in joined)
            assert any("--tool=--help" in argv for argv in joined)
            assert any("--aligner=--help" in argv for argv in joined)
            assert any("--source=--help" in argv for argv in joined)
            assert any("--provider=--help" in argv for argv in joined)
        finally:
            await h.shutdown()

    asyncio.run(run())
