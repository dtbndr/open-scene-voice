"""CLI entrypoint for scenevoice-local (`setup`, `status`, `serve`)."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import signal
import sys
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from scenevoice_local.discovery import (
    DEFAULT_TTS_PACK_NAME,
    PACK_BY_NAME,
    DiscoveredTtsModel,
    ModelDiscoveryError,
    discover_data_dir,
    resolve_tts_model,
)
from scenevoice_local.paths import (
    ESPEAK_MAX_PATH_LEN,
    asr_models_dir,
    espeak_data_dir,
    espeak_ready,
    resolve_data_dir,
)


def _single_line(message: str) -> str:
    return " ".join(part.strip() for part in message.splitlines() if part.strip()) or "Unknown error"


def _emit_error(message: str) -> None:
    print(f"error: {_single_line(message)}", file=sys.stderr)


def _model_to_dict(model: DiscoveredTtsModel, default_tts: str | None) -> dict[str, Any]:
    return {
        "id": model.id,
        "pack": model.pack,
        "path": str(model.model_dir),
        "model_type": model.model_type,
        "language": model.language,
        "sample_rate": model.sample_rate,
        "speakers": list(model.speakers),
        "default_speaker": model.default_speaker,
        "supports_instructions": False,
        "supports_cloning": model.supports_cloning,
        "requires_espeak": model.requires_espeak,
        "default": model.id == default_tts,
    }


def _format_status_text(payload: dict[str, Any]) -> str:
    lines = [
        f"Data dir: {payload['data_dir']}",
        f"espeak-ng-data: {'ready' if payload['espeak_ready'] else 'not ready'} ({payload['espeak_data_dir']})",
        f"ASR ({payload['asr']['id']}): {'ready' if payload['asr']['ready'] else 'not ready'} ({payload['asr']['path']})",
        f"Default TTS: {payload['default_tts'] or 'none'}",
    ]
    models = payload["tts_models"]
    if models:
        lines.append("TTS models:")
        for m in models:
            tag = " [default]" if m["default"] else ""
            lines.append(f"  - {m['id']} ({m['model_type']}, {len(m['speakers'])} speaker(s)){tag}")
    else:
        lines.append("TTS models: none")
    if "selected_tts" in payload:
        sel = payload["selected_tts"]
        lines.append(f"Selected TTS: {sel['id']} ({sel['path']})")
    return "\n".join(lines)


def _cmd_setup(args: argparse.Namespace) -> int:
    from scenevoice_local.setup_models import SetupError, run_setup

    try:
        result = run_setup(data_dir=args.data_dir, tts=args.voice_pack, skip_asr=args.skip_asr, force=args.force)
    except (SetupError, ModelDiscoveryError, OSError) as exc:
        _emit_error(str(exc))
        return 1
    asr_state = "skipped" if result.asr_skipped else ("downloaded" if result.asr_downloaded else "cached")
    tts_state = "downloaded" if result.tts_downloaded else "cached"
    print(f"Setup complete in {result.data_dir}: tts={result.tts_model_id} ({tts_state}), asr=base.en ({asr_state})")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    data_dir = resolve_data_dir(args.data_dir)
    state = discover_data_dir(data_dir)
    payload: dict[str, Any] = {
        "ok": True,
        "data_dir": str(data_dir),
        "espeak_data_dir": str(espeak_data_dir(data_dir)),
        "espeak_ready": state.espeak_ready,
        "default_tts": state.default_tts,
        "tts_models": [_model_to_dict(m, state.default_tts) for m in state.tts_models],
        "asr": {
            "id": "base.en",
            "ready": state.asr_ready,
            "path": str(asr_models_dir(data_dir)),
        },
    }

    exit_code = 0
    if args.tts_model is not None:
        try:
            selected = resolve_tts_model(data_dir, args.tts_model)
            payload["selected_tts"] = _model_to_dict(selected, state.default_tts)
        except (ModelDiscoveryError, OSError) as exc:
            payload["ok"] = False
            payload["error"] = _single_line(str(exc))
            exit_code = 1

    if args.json:
        print(json.dumps(payload))
    else:
        print(_format_status_text(payload))
        if not payload["ok"]:
            _emit_error(payload["error"])
    return exit_code


def _espeak_failure_reason(data_dir: Path) -> str:
    edir = espeak_data_dir(data_dir)
    if edir.is_symlink():
        return f"espeak-ng-data at {edir} must not be a symlink; run 'scenevoice-local setup --force'."
    resolved = edir.resolve()
    if len(str(resolved)) > ESPEAK_MAX_PATH_LEN:
        return (
            f"Resolved espeak-ng-data path is {len(str(resolved))} chars (max {ESPEAK_MAX_PATH_LEN}): "
            f"{resolved}; set SCENEVOICE_LOCAL_DATA_DIR to a shorter directory."
        )
    return f"espeak-ng-data is missing or incomplete at {edir}; run 'scenevoice-local setup' first."


def _install_signal_handlers(server: Any) -> dict[int, Any]:
    shutdown_started = threading.Event()

    def _handle_signal(_signum: int, _frame: Any) -> None:
        if not shutdown_started.is_set():
            shutdown_started.set()
            threading.Thread(target=server.shutdown, daemon=True).start()

    sig_nums: list[int] = [signal.SIGINT, signal.SIGTERM]
    sigbreak = getattr(signal, "SIGBREAK", None)
    if isinstance(sigbreak, int):
        sig_nums.append(sigbreak)

    previous: dict[int, Any] = {}
    for signum in sig_nums:
        try:
            previous[signum] = signal.signal(signum, _handle_signal)
        except (OSError, ValueError):
            continue
    return previous


def _restore_signal_handlers(previous: dict[int, Any]) -> None:
    for signum, handler in previous.items():
        with contextlib.suppress(OSError, ValueError):
            signal.signal(signum, handler)


def _cmd_serve(args: argparse.Namespace) -> int:
    if args.port < 0 or args.port > 65535:
        _emit_error(f"Invalid port {args.port}: must be in 0..65535")
        return 1

    sys.stdout.flush()
    saved_stdout_fd = os.dup(1)
    ready_out: Any = None
    try:
        ready_fd = os.dup(saved_stdout_fd)
        ready_out = os.fdopen(ready_fd, "w", encoding="utf-8", closefd=True)
        os.dup2(2, 1)
        with contextlib.redirect_stdout(sys.stderr):
            from scenevoice_local.offline import enforce_offline_env

            enforce_offline_env()
            data_dir = resolve_data_dir(args.data_dir)

            tts_engine: Any = None
            asr_engine: Any = None

            if args.mode in ("tts", "all"):
                try:
                    model = resolve_tts_model(data_dir, args.tts_model)
                except (ModelDiscoveryError, OSError) as exc:
                    if args.tts_model is None:
                        _emit_error(f"No TTS model found in {data_dir}; run 'scenevoice-local setup' first.")
                    else:
                        _emit_error(str(exc))
                    return 1

                if model.requires_espeak and not espeak_ready(data_dir):
                    _emit_error(_espeak_failure_reason(data_dir))
                    return 1

                try:
                    from scenevoice_local.tts_engine import TtsEngine

                    tts_engine = TtsEngine(
                        model,
                        espeak_data_dir(data_dir) if model.requires_espeak else None,
                    )
                except Exception as exc:
                    _emit_error(f"Failed to load TTS model {model.id!r}: {exc}")
                    return 1

            if args.mode in ("asr", "all"):
                try:
                    from scenevoice_local.asr_engine import AsrEngine

                    asr_engine = AsrEngine(data_dir)
                except Exception as exc:
                    _emit_error(str(exc))
                    return 1

            try:
                from scenevoice_local.server import create_server

                server = create_server(
                    host="127.0.0.1",
                    port=args.port,
                    mode=args.mode,
                    tts_engine=tts_engine,
                    asr_engine=asr_engine,
                )
            except Exception as exc:
                _emit_error(f"Failed to bind local server: {exc}")
                return 1

            prev_handlers = _install_signal_handlers(server)
            try:
                ready_out.write(f"READY http://127.0.0.1:{server.server_port}\n")
                ready_out.flush()
                with contextlib.suppress(KeyboardInterrupt):
                    server.serve_forever()
            finally:
                with contextlib.suppress(Exception):
                    server.server_close()
                _restore_signal_handlers(prev_handlers)
            return 0
    finally:
        with contextlib.suppress(Exception):
            sys.stderr.flush()
        try:
            if ready_out is not None:
                ready_out.close()
        finally:
            os.dup2(saved_stdout_fd, 1)
            os.close(saved_stdout_fd)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scenevoice-local",
        description="Standalone offline local TTS and ASR companion for SceneVoice.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_setup = sub.add_parser("setup", help="Download a built-in TTS voice pack, stage espeak-ng-data, and cache Whisper base.en.")
    p_setup.add_argument("--voice-pack", choices=tuple(PACK_BY_NAME), default=DEFAULT_TTS_PACK_NAME, help=f"Built-in TTS pack (default: {DEFAULT_TTS_PACK_NAME}).")
    p_setup.add_argument("--skip-asr", action="store_true", help="Skip downloading the Whisper base.en ASR model.")
    p_setup.add_argument("--force", action="store_true", help="Re-download and re-stage cached models and espeak data.")
    p_setup.add_argument("--data-dir", default=None, help="Override the scenevoice-local data directory.")
    p_setup.set_defaults(func=_cmd_setup)

    p_status = sub.add_parser("status", help="Inspect cached models and readiness strictly offline.")
    p_status.add_argument("--json", action="store_true", help="Emit machine-readable JSON status.")
    p_status.add_argument("--tts-model", default=None, help="Validate a specific TTS pack name, cached id, or directory.")
    p_status.add_argument("--data-dir", default=None, help="Override the scenevoice-local data directory.")
    p_status.set_defaults(func=_cmd_status)

    p_serve = sub.add_parser("serve", help="Run the strict-offline loopback HTTP server.")
    p_serve.add_argument("--mode", choices=("all", "tts", "asr"), default="all", help="Endpoints to serve (default: all).")
    p_serve.add_argument("--tts-model", default=None, help="TTS pack name, cached id, or custom model directory.")
    p_serve.add_argument("--port", type=int, default=0, help="Loopback port to bind (0 selects an ephemeral port).")
    p_serve.add_argument("--data-dir", default=None, help="Override the scenevoice-local data directory.")
    p_serve.set_defaults(func=_cmd_serve)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    return int(args.func(args))
