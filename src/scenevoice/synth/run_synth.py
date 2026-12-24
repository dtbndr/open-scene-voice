import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from scenevoice.progress import Failure, failure_kind
from scenevoice.synth.check_elevenlabs_options import check_unsupported_options
from scenevoice.synth.check_instruction import check_instruction
from scenevoice.synth.check_model import check_model
from scenevoice.synth.check_voice import check_voice
from scenevoice.synth.final_ok_text import final_ok_text
from scenevoice.synth.make_record_hook import make_record_hook
from scenevoice.synth.make_scene_event import make_scene_event
from scenevoice.synth.make_synth_say import make_synth_say
from scenevoice.synth.models import MODELS
from scenevoice.synth.pause_stitch import spoken_segment_count
from scenevoice.synth.provider import Provider, ProviderError, ProviderFactory
from scenevoice.synth.provider_registry import ELEVENLABS, provider_for_model
from scenevoice.synth.record_settings import RecordSettings
from scenevoice.synth.redact_secret import redact_secret
from scenevoice.synth.resolved_custom_voice import (
    CUSTOM_VOICE_PREFIX,
    ResolvedCustomVoice,
    check_custom_voice_syntax,
    resolve_custom_voice,
)
from scenevoice.synth.run_preflight import run_preflight
from scenevoice.synth.serialize_record import serialize_record
from scenevoice.synth.synth_scenes import synth_scenes
from scenevoice.synth.write_record_file import write_record_file
from scenevoice.tools.local_starter import probe_local_starter
from scenevoice.tools.settings import LOCAL_TTS_MODEL, SETTING_NAMES, resolve_setting
from scenevoice.tools.stop_signals import StopSignals
from scenevoice.voices import VoiceLibraryError


def run_synth(
    plan_path: str | Path | None,
    stdin,
    process_env: Mapping[str, str],
    dotenv_path: str | Path,
    out_dir: str | Path,
    voice: str,
    model: str,
    instruction: str | None,
    provider_factory: ProviderFactory,
    stderr,
    scene: int | Sequence[int] | None = None,
    key_file_path: str | Path | None = None,
    progress_mode: str = "text",
    strict_markup: bool = False,
    dry_run: bool = False,
    stdout=None,
) -> int:
    """Run the offline synth core; returns 0 on success, 1 on any failure. Writes stdout only under dry_run."""
    secrets: list[str | None] = []

    say = make_synth_say(stderr, secrets, progress_mode)
    json_mode = progress_mode == "json"

    def fail(text: str, kind: str) -> int:
        """`kind` is the phase-rule kind for a plain text; a Failure keeps its own."""
        if isinstance(text, Failure):  # read before say() redacts the text into a plain str
            fields = dict(kind=text.kind, scene=text.scene, line=text.line, status=text.status)
        else:
            fields = dict(kind=kind, scene=None, line=None, status=None)
        say("FAIL " + text, **fields)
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
    if spec.check_ready is not None:  # a local provider must be usable before voice membership or any output file
        not_ready = spec.check_ready(process_env, model)
        if not_ready is not None:
            return fail(not_ready, "invalid_input")

    custom_model: str | None = None
    supports_cloning: bool | None = spec.cloning_support_for(model)
    if model == "local-custom":
        probe = probe_local_starter(process_env)
        if probe.custom_model is None:
            return fail(probe.custom_error or f"{LOCAL_TTS_MODEL} is not ready", "invalid_input")
        custom_model = str(Path(probe.custom_model.path).expanduser().resolve())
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

    def body_check(scenes):
        return spec.check_body_limit(scenes, model)

    settings = RecordSettings(
        voice,
        model,
        instruction,
        custom_model=custom_model,
        voice_ref_sha256=custom_voice.sha256 if custom_voice is not None else None,
        voice_ref_text=(
            (custom_voice.transcript.strip() or None)
            if (custom_voice is not None and spec.sends_voice_ref_text and custom_voice.transcript is not None)
            else None
        ),
        elevenlabs_voice_id=(
            custom_voice.elevenlabs.voice_id
            if (spec is ELEVENLABS and custom_voice is not None and custom_voice.elevenlabs is not None)
            else None
        ),
    )

    buffered_notes: list[str] = []

    def note(text: str) -> None:
        if dry_run:
            buffered_notes.append(text)
        else:
            say("NOTE " + text)

    prepared = run_preflight(
        plan_path, stdin, process_env, dotenv_path, out_dir, scene,
        spec=spec, body_check=body_check, settings=settings, note=note,
        key_file_path=key_file_path, model=model, check_ready=False,
        strict_markup=strict_markup, dry_run=dry_run,
    )  # fmt: skip
    if isinstance(prepared, str):
        return fail(prepared, "invalid_input")  # a Failure (missing key) keeps its own kind
    if secret_name:
        secrets.append(prepared.env.get(secret_name))
    if dry_run:
        hosted = bool(spec.env_names)
        requests = sum(
            spoken_segment_count(prepared.scene_segments[s.ordinal]) for s in prepared.scenes
        )
        redacted_notes = [_redact_all(text, secrets) for text in buffered_notes]
        payload = {
            "command": "synth",
            "dry_run": True,
            "provider": spec.id,
            "model": model,
            "voice": voice,
            "mode": "scene" if scene is not None else "full",
            "hosted": hosted,
            "requests": requests,
            "hosted_requests": requests if hosted else 0,
            "total_scenes": prepared.total,
            "target_scenes": [s.ordinal for s in prepared.scenes],
            "characters": sum(len(s.body) for s in prepared.scenes),
            "unsupported_markup": {
                str(s.ordinal): list(tags)
                for s in prepared.scenes
                if (tags := prepared.unsupported_markup.get(s.ordinal))
            },
            "out_dir": str(out_dir),
            "notes": redacted_notes,
        }
        _write_json_stdout(stdout if stdout is not None else sys.stdout, payload)
        return 0
    record_hook = None
    if scene is None:  # full run: empty record first, then one rewrite per scene (D8, D9)
        written = write_record_file(out_dir, serialize_record([]))
        if written is not None:
            return fail(written, "invalid_input")
        record_hook = make_record_hook(out_dir, settings, [])
    else:  # scene mode: the parsed entries stay in memory; the record is never re-read (D12)
        record_hook = make_record_hook(out_dir, settings, prepared.entries)
    # A keyless provider gets only safe runtime paths and resolved tool settings.
    factory_env = prepared.env if spec.env_names else _keyless_factory_env(process_env)
    provider: Provider | None = None
    signals = StopSignals()
    signals.install()
    try:
        try:
            factory_kwargs: dict[str, Any] = {}
            if not spec.env_names:
                factory_kwargs["directory"] = out_dir
            if custom_voice is not None:
                factory_kwargs["custom_voice"] = custom_voice
            provider = provider_factory(factory_env, model, **factory_kwargs)
        except ProviderError as error:
            kind = error.kind or failure_kind("tts", error.status, transport=error.transport)
            return fail(Failure(str(error), kind, status=error.status), "other")
        failure = synth_scenes(
            prepared.scenes, instruction, voice, out_dir, provider,
            (lambda text: None) if json_mode else say, prepared.total,
            plan=prepared.plan, scene_segments=prepared.scene_segments,
            record_hook=record_hook,
            scene_event=make_scene_event(say) if json_mode else None,
        )  # fmt: skip
        if failure is not None:
            return fail(failure, "other")  # a Failure keeps its own kind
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
    say(final_ok_text(prepared.scenes, scene, out_dir))
    return 0


_KEYLESS_ENV_VARS = (
    "PATH",
    "HOME",
    "TMPDIR",
    "XDG_CONFIG_HOME",
    "XDG_CACHE_HOME",
    "XDG_DATA_HOME",
    "SCENEVOICE_LOCAL_DATA_DIR",
    "SCENEVOICE_TOOLS_FILE",
    "SCENEVOICE_VOICES_DIR",
    "SYSTEMROOT",
    "WINDIR",
    "COMSPEC",
    "PATHEXT",
    "USERPROFILE",
    "LOCALAPPDATA",
    "APPDATA",
    "TEMP",
    "TMP",
)


def _keyless_factory_env(process_env: Mapping[str, str]) -> dict[str, str]:
    """Safe runtime paths and resolved tool settings; never provider keys or .env."""
    env: dict[str, str] = {}
    upper_env = {k.upper(): v for k, v in process_env.items()}
    for name in _KEYLESS_ENV_VARS:
        if name in process_env:
            env[name] = process_env[name]
        elif name in upper_env:
            env[name] = upper_env[name]
    for name in SETTING_NAMES:
        resolved = resolve_setting(name, process_env)
        if resolved.value is not None:
            env[name] = resolved.value
    return env


def _redact_all(text: str, secrets: Sequence[str | None]) -> str:
    for secret in secrets:
        text = redact_secret(text, secret)
    return text


def _write_json_stdout(stream, payload: dict[str, Any]) -> None:
    json_line = json.dumps(payload, ensure_ascii=False) + "\n"
    buf = getattr(stream, "buffer", None)
    if buf is not None:
        buf.write(json_line.encode("utf-8"))
        buf.flush()
    else:
        stream.write(json_line)
