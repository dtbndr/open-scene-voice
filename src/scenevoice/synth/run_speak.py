"""Offline-testable core for `scenevoice speak`: validate inputs, synthesize one WAV, write atomically."""

import os
import stat
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from scenevoice.keys.missing_key_message import missing_key_message
from scenevoice.markup import (
    MarkupError,
    SpokenSegment,
    compile_segments,
    parse_markup,
    strip_nodes,
    supports_native_pauses,
)
from scenevoice.progress import Failure, failure_kind
from scenevoice.synth.check_elevenlabs_options import check_unsupported_options
from scenevoice.synth.check_instruction import check_instruction
from scenevoice.synth.check_model import check_model
from scenevoice.synth.check_voice import check_voice
from scenevoice.synth.is_text_blank import is_text_blank
from scenevoice.synth.limits import SPEAK_MAX_CHARS
from scenevoice.synth.make_synth_say import make_synth_say
from scenevoice.synth.models import MODELS
from scenevoice.synth.pause_stitch import (
    check_stitched_silence_budget,
    spoken_segment_count,
    synthesize_segments,
)
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.provider import (
    Provider,
    ProviderError,
    ProviderFactory,
)
from scenevoice.synth.provider_registry import provider_for_model
from scenevoice.synth.resolve_env import resolve_env
from scenevoice.synth.resolved_custom_voice import (
    CUSTOM_VOICE_PREFIX,
    ResolvedCustomVoice,
    check_custom_voice_syntax,
    resolve_custom_voice,
)
from scenevoice.synth.run_synth import (
    _keyless_factory_env,
    _redact_all,
    _write_json_stdout,
)
from scenevoice.synth.write_wav import _current_umask
from scenevoice.tools.local_starter import probe_local_starter
from scenevoice.tools.settings import LOCAL_TTS_MODEL
from scenevoice.tools.stop_signals import StopSignals
from scenevoice.validation import Violation
from scenevoice.voices import VoiceLibraryError

_STDIN_MAX_BYTES = (SPEAK_MAX_CHARS + 1) * 4


def _check_speak_target(
    out_path: str | Path, key_file_path: str | Path | None
) -> Path | Violation:
    """Validate --out: parent must be an existing dir; target must be absent or regular; never the active key file."""
    raw = str(out_path)
    if is_text_blank(raw):
        return Violation("out-path", "--out path must not be blank")
    out = Path(out_path)
    if not out.parent.is_dir():
        return Violation("out-path", f"parent directory does not exist: {out.parent}")
    try:
        mode = os.lstat(out).st_mode
    except FileNotFoundError:
        pass
    except OSError:
        return Violation("out-path", f"could not check {out}")
    else:
        if not stat.S_ISREG(mode):
            return Violation("out-path", f"{out} exists and is not a regular file")
    if key_file_path is not None:
        key_path = Path(key_file_path)
        try:
            if out.resolve() == key_path.resolve():
                return Violation("out-path", "--out must not target the active key file")
        except OSError:
            pass
        try:
            if out.exists() and key_path.exists() and os.path.samefile(out, key_path):
                return Violation("out-path", "--out must not target the active key file")
        except OSError:
            pass
    return out


def _read_speak_text(text: str | None, stdin) -> str | Violation:
    """Resolve and validate speak text from positional argument or bounded UTF-8 stdin read."""
    if text is None or text == "-":
        try:
            interactive = stdin.isatty()
        except (AttributeError, ValueError):
            return Violation("speak-text", "no text given and stdin is not readable")
        if interactive:
            return Violation("speak-text", "no text given and stdin is a terminal")
        buf = getattr(stdin, "buffer", None)
        try:
            if buf is not None:
                raw_bytes = buf.read(_STDIN_MAX_BYTES + 1)
                if len(raw_bytes) > _STDIN_MAX_BYTES:
                    return Violation("speak-text", f"text must be at most {SPEAK_MAX_CHARS} characters")
                body = raw_bytes.decode("utf-8")
            else:
                body = stdin.read(SPEAK_MAX_CHARS + 1)
        except UnicodeDecodeError:
            return Violation("speak-text", "stdin is not valid UTF-8")
        except OSError:
            return Violation("speak-text", "could not read text from stdin")
    else:
        body = text
        try:
            body.encode("utf-8")
        except UnicodeEncodeError:
            return Violation("speak-text", "text cannot be encoded as UTF-8")
    if is_text_blank(body):
        return Violation("speak-text", "text must not be blank")
    if len(body) > SPEAK_MAX_CHARS:
        return Violation("speak-text", f"text must be at most {SPEAK_MAX_CHARS} characters")
    return body


def _write_speak_wav(out: Path, wav: bytes) -> Violation | None:
    """Atomically write WAV bytes to `out` via a same-directory temp file (never ending .wav) with umask mode."""
    temp: str | None = None
    try:
        fd, temp = tempfile.mkstemp(prefix=".speak-", suffix=".tmp", dir=out.parent)
        with os.fdopen(fd, "wb") as handle:
            handle.write(wav)
        os.chmod(temp, 0o666 & ~_current_umask())
        os.replace(temp, out)
        return None
    except OSError:
        if temp is not None:
            try:
                os.remove(temp)
            except OSError:
                pass
        return Violation("out-path", f"could not write {out}")


def run_speak(
    text: str | None,
    stdin,
    process_env: Mapping[str, str],
    dotenv_path: str | Path,
    out_path: str | Path,
    voice: str,
    model: str,
    instruction: str | None,
    provider_factory: ProviderFactory,
    stderr,
    key_file_path: str | Path | None = None,
    progress_mode: str = "text",
    strict_markup: bool = False,
    dry_run: bool = False,
    stdout=None,
) -> int:
    """Run the offline speak core; returns 0 on success, 1 on any failure. Writes stdout only under dry_run."""
    secrets: list[str | None] = []
    say = make_synth_say(stderr, secrets, progress_mode, command="speak")

    def fail(message: str, kind: str) -> int:
        if isinstance(message, Failure):
            fields = dict(
                kind=message.kind, scene=message.scene, line=message.line, status=message.status
            )
        else:
            fields = dict(kind=kind, scene=None, line=None, status=None)
        say("FAIL " + message, **fields)
        return 1

    model_violation = check_model(model)
    if model_violation is not None:
        return fail(model_violation.message, "invalid_input")
    spec = provider_for_model(model)
    if spec is None:  # unreachable after check_model; narrows the type
        return fail(f"model must be one of {', '.join(MODELS)}", "invalid_input")
    secret_name = spec.secret_env_name
    if secret_name:
        secrets.append(process_env.get(secret_name))

    if spec.check_ready is not None:
        not_ready = spec.check_ready(process_env, model)
        if not_ready is not None:
            return fail(not_ready, "invalid_input")
    supports_cloning: bool | None = spec.cloning_support_for(model)
    if model == "local-custom":
        probe = probe_local_starter(process_env)
        if probe.custom_model is None:
            return fail(probe.custom_error or f"{LOCAL_TTS_MODEL} is not ready", "invalid_input")
        supports_cloning = probe.custom_model.supports_cloning

    violation = check_custom_voice_syntax(model, voice, supports_cloning=supports_cloning)
    if violation is None and supports_cloning is not True:
        voices = spec.voices_for(process_env, model=model)
        violation = check_voice(voice, voices, spec.voice_error_for(voices))
    if violation is None and spec.validate_voice is not None:
        violation = spec.validate_voice(model, voice)
    if violation is None:
        violation = check_unsupported_options(spec, instruction)
    if violation is None and spec.accepts_instruction and instruction is not None:
        violation = check_instruction(instruction)
    if violation is not None:
        return fail(violation.message, "invalid_input")

    custom_voice: ResolvedCustomVoice | None = None
    if supports_cloning is True or (supports_cloning is None and voice.startswith(CUSTOM_VOICE_PREFIX)):
        try:
            custom_voice = resolve_custom_voice(voice, process_env)
        except VoiceLibraryError as exc:
            return fail(str(exc), "invalid_input")
        if spec.validate_custom_voice is not None:
            custom_voice_violation = spec.validate_custom_voice(custom_voice)
            if custom_voice_violation is not None:
                return fail(custom_voice_violation.message, "invalid_input")

    target = _check_speak_target(out_path, key_file_path)
    if isinstance(target, Violation):
        return fail(target.message, "invalid_input")

    body = _read_speak_text(text, stdin)
    if isinstance(body, Violation):
        return fail(body.message, "invalid_input")

    parsed = parse_markup(body)
    if isinstance(parsed, MarkupError):
        return fail(parsed.message, "invalid_input")
    compiled = compile_segments(parsed, model)
    if strict_markup and compiled.unsupported_tags:
        return fail(
            f"unsupported markup for {model}: {', '.join(compiled.unsupported_tags)}",
            "invalid_input",
        )
    stripped_body = strip_nodes(parsed)
    if supports_native_pauses(model):
        first = compiled.segments[0]
        assert isinstance(first, SpokenSegment)
        limit_body = first.text
    else:
        limit_body = stripped_body

    body_limit = spec.check_body_limit([PlanScene(1, "speak", limit_body)], model)
    if body_limit is not None:
        return fail(body_limit.message, "invalid_input")

    budget = check_stitched_silence_budget(compiled.segments)
    if budget is not None:
        return fail(budget.message, "invalid_input")

    buffered_notes: list[str] = []

    def note(message: str) -> None:
        if dry_run:
            buffered_notes.append(message)
        else:
            say("NOTE " + message)

    env: dict[str, str] | list[str] | Violation = {}
    if spec.env_names:
        env = resolve_env(
            process_env, dotenv_path, spec.env_names, key_file=key_file_path, warn=note
        )
        if isinstance(env, Violation):
            return fail(env.message, "invalid_input")
        if isinstance(env, list):
            return fail(Failure(missing_key_message(env, key_file_path), "missing_key"), "missing_key")
        if secret_name:
            secrets.append(env.get(secret_name))

    if compiled.unsupported_tags:
        label = "tag" if len(compiled.unsupported_tags) == 1 else "tags"
        note(f"{model} does not support markup {label} {', '.join(compiled.unsupported_tags)}; stripped")
    if spec.env_names:
        split_count = spoken_segment_count(compiled.segments)
        if split_count > 1:
            note(f"pause synthesis splits text into {split_count} hosted requests for {model}")

    if dry_run:
        hosted = bool(spec.env_names)
        requests = spoken_segment_count(compiled.segments)
        redacted_notes = [_redact_all(msg, secrets) for msg in buffered_notes]
        payload = {
            "command": "speak",
            "dry_run": True,
            "provider": spec.id,
            "model": model,
            "voice": voice,
            "hosted": hosted,
            "requests": requests,
            "hosted_requests": requests if hosted else 0,
            "characters": len(limit_body),
            "unsupported_markup": list(compiled.unsupported_tags),
            "out_path": str(out_path),
            "notes": redacted_notes,
        }
        _write_json_stdout(stdout if stdout is not None else sys.stdout, payload)
        return 0

    factory_env = env if spec.env_names else _keyless_factory_env(process_env)
    provider: Provider | None = None
    signals = StopSignals()
    signals.install()
    try:
        try:
            factory_kwargs: dict[str, Any] = {}
            if not spec.env_names:
                factory_kwargs["directory"] = target.parent
            if custom_voice is not None:
                factory_kwargs["custom_voice"] = custom_voice
            provider = provider_factory(factory_env, model, **factory_kwargs)
            result = synthesize_segments(
                compiled.segments,
                voice=voice,
                instruction=instruction,
                provider=provider,
                stripped_text=stripped_body,
            )
        except ProviderError as error:
            kind = error.kind or failure_kind("tts", error.status, transport=error.transport)
            return fail(Failure(str(error), kind, status=error.status), "other")
        if isinstance(result, Violation):
            return fail(Failure(result.message, "other"), "other")
        write_err = _write_speak_wav(target, result.wav)
        if write_err is not None:
            return fail(Failure(write_err.message, "other"), "other")
    except KeyboardInterrupt:
        return fail("interrupted", "other")
    finally:
        signals.latch()
        try:
            close = getattr(provider, "close", None)
            if callable(close):
                close()
        finally:
            signals.restore()
    say(f"OK wrote {target}")
    return 0
