import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from scenevoice.align.align_scene import align_scene
from scenevoice.align.check_timings_path import check_timings_path
from scenevoice.align.format_notes import format_notes
from scenevoice.align.format_ok import format_ok
from scenevoice.align.local_aligner import (
    AlignerUnavailable,
    LocalAligner,
    LocalAlignerFactory,
    check_local_aligner_ready,
    make_local_http_aligner,
    make_local_starter_aligner,
)
from scenevoice.align.make_align_say import make_align_say
from scenevoice.align.match_constants import ALIGN_ENV_NAMES
from scenevoice.align.route_record import route_record
from scenevoice.align.say_scene import say_scene
from scenevoice.align.serialize_timings import serialize_timings
from scenevoice.align.transcriber import TranscriberFactory
from scenevoice.align.write_timings_file import write_timings_file
from scenevoice.keys import missing_key_message
from scenevoice.pack import (
    SAMPLE_FRAMES_PER_TIMELINE_FRAME,
    check_pack_audio_dir,
    check_pack_dir,
    check_pack_plan,
)
from scenevoice.progress import Failure
from scenevoice.synth import (
    load_record,
    load_scene_wavs,
    provider_for_model,
    redact_secret,
    resolve_env,
)
from scenevoice.tools.stop_signals import StopSignals
from scenevoice.validation import Violation

_KEY = ALIGN_ENV_NAMES[0]
_LOCAL_VOICE_NOT_READY = (
    "This pack uses {name}, so line markers are found on your computer, and {problem}"
)


def _local_provider(directory: str | Path, local: set[int]) -> tuple[str | None, str]:
    """The provider id and display name of the local provider of the pack (one provider per script)."""
    record = load_record(Path(directory))
    if not isinstance(record, tuple):
        return None, "a local voice"
    for entry in record:
        spec = provider_for_model(entry.model)
        if entry.ordinal in local and spec is not None:
            return spec.id, spec.display_name or spec.id.capitalize()
    return None, "a local voice"


def _select_local_factory(
    aligner: str | None,
    provider_id: str | None,
    local_aligner_factory: LocalAlignerFactory | None,
) -> LocalAlignerFactory:
    if local_aligner_factory is not None:
        return local_aligner_factory
    if aligner == "local":
        return make_local_starter_aligner
    if aligner == "local-http":
        return make_local_http_aligner
    if provider_id == "local":
        return make_local_starter_aligner
    return make_local_http_aligner


def run_align(
    plan_path: str | Path | None,
    stdin,
    process_env: Mapping[str, str],
    dotenv_path: str | Path,
    directory: str | Path,
    transcriber_factory: TranscriberFactory,
    stderr,
    key_file_path: str | Path | None = None,
    progress_mode: str = "text",
    aligner: str | None = None,
    local_aligner_factory: LocalAlignerFactory | None = None,
    dry_run: bool = False,
    stdout=None,
) -> int:
    """Checks 2 to 8 in contract order; stdout stays empty; returns 0 or 1."""
    secrets = [process_env.get(_KEY)]
    say = make_align_say(stderr, secrets, progress_mode)
    json_mode = progress_mode == "json"

    def fail(text: str, kind: str) -> int:
        """`kind` is the phase-rule kind for a plain text; a Failure keeps its own."""
        if isinstance(text, Failure):  # read before say() redacts the text into a plain str
            fields = dict(kind=text.kind, scene=text.scene, line=text.line, status=text.status)
        else:
            fields = dict(kind=kind, scene=None, line=None, status=None)
        say("FAIL " + text, **fields)
        return 1

    if plan_path is None:
        try:
            interactive = stdin.isatty()
        except (AttributeError, ValueError):
            return fail("no PLAN given and stdin is not readable", "invalid_input")
        if interactive:
            return fail("no PLAN given and stdin is a terminal", "invalid_input")
    scenes = check_pack_plan(plan_path, stdin)
    if isinstance(scenes, str):
        return fail(scenes, "invalid_input")
    for check in (check_pack_dir, check_pack_audio_dir, check_timings_path):
        problem = check(directory)
        if problem is not None:
            return fail(problem, "invalid_input")
    wavs = load_scene_wavs(scenes, directory, SAMPLE_FRAMES_PER_TIMELINE_FRAME)
    if isinstance(wavs, str):
        return fail(wavs, "invalid_input")
    routing = route_record(scenes, wavs, directory)
    if isinstance(routing, str):
        return fail(routing, "invalid_input")
    if aligner is None and routing.mismatched:
        # Paid call without confirm: a scene edited since voicing is never transcribed unless a flag asks.
        n = routing.mismatched[0]
        return fail(
            f"synth_record.json alignment text differs from plan body for scene {n}, re-run synth --scene {n}, "
            "or run align with --aligner local to time the existing audio at no cost",
            "invalid_input",
        )
    transcriber = None
    local_aligner: LocalAligner | None = None
    use_local = aligner in ("local", "local-http")
    # Scenes of a local provider align on this computer unless the caller explicitly asked for OpenRouter
    # (paid call only on an explicit flag); then they are transcribed like any other scene.
    local_scenes = set() if aligner == "openrouter" else set(routing.local)
    local_provider_id, local_name = _local_provider(directory, local_scenes) if local_scenes else (None, "")
    needs_transcription = any(
        route is None and scene.ordinal not in local_scenes
        for scene, route in zip(scenes, routing.routes, strict=True)
    )
    if dry_run:
        record_scenes = [
            scene.ordinal
            for scene, route in zip(scenes, routing.routes, strict=True)
            if route is not None
        ]
        local_scene_ordinals = [
            scene.ordinal
            for scene, route in zip(scenes, routing.routes, strict=True)
            if route is None and (use_local or scene.ordinal in local_scenes)
        ]
        hosted_scenes = [
            scene.ordinal
            for scene, route in zip(scenes, routing.routes, strict=True)
            if route is None and not use_local and scene.ordinal not in local_scenes
        ]
        local_aligner_kind: str | None = (
            None
            if not local_scene_ordinals
            else (
                "local"
                if aligner == "local" or (aligner is None and local_provider_id == "local")
                else "local-http"
            )
        )
        if local_aligner_kind is not None:
            problem = check_local_aligner_ready(local_aligner_kind, process_env)
            if problem is not None:
                text = (
                    _LOCAL_VOICE_NOT_READY.format(name=local_name, problem=problem)
                    if aligner is None and local_scenes
                    else problem
                )
                return fail(Failure(text, kind="other"), "other")
        buffered_notes: list[str] = []
        if hosted_scenes:
            env = resolve_env(
                process_env,
                dotenv_path,
                ALIGN_ENV_NAMES,
                key_file=key_file_path,
                warn=buffered_notes.append,
            )
            if isinstance(env, Violation):
                return fail(env.message, "invalid_input")
            if isinstance(env, list):
                return fail(missing_key_message(env, key_file_path), "missing_key")
            secrets.append(env[_KEY])
        word = "aligned locally" if use_local else "transcribed"
        if routing.no_file:
            buffered_notes.append(f"no synth_record.json, all scenes {word}")
        for scene in scenes:
            if scene.ordinal in routing.mismatched:
                buffered_notes.append(f"scene {scene.ordinal}: alignment text differs from plan body, {word}")
        payload = {
            "command": "align",
            "dry_run": True,
            "aligner": aligner,
            "hosted": len(hosted_scenes) > 0,
            "hosted_requests": len(hosted_scenes),
            "total_scenes": len(scenes),
            "record_scenes": record_scenes,
            "local_scenes": local_scene_ordinals,
            "hosted_scenes": hosted_scenes,
            "local_aligner": local_aligner_kind,
            "dir": str(directory),
            "notes": [_redact_all(note, secrets) for note in buffered_notes],
        }
        _write_json_stdout(stdout if stdout is not None else sys.stdout, payload)
        return 0
    signals = StopSignals()
    signals.install()
    try:
        if local_scenes or (use_local and needs_transcription):
            # The local path reads no key, .env or key file and never builds the OpenRouter client.
            factory = _select_local_factory(aligner, local_provider_id, local_aligner_factory)
            try:
                local_aligner = factory(process_env, directory)
            except AlignerUnavailable as error:
                text = (
                    _LOCAL_VOICE_NOT_READY.format(name=local_name, problem=error)
                    if aligner is None and local_scenes
                    else str(error)
                )
                return fail(Failure(text, kind="other"), "other")
        if needs_transcription and not use_local:
            # Check 5a: the key file, like ./.env, is read only when some scene needs transcription.
            env = resolve_env(
                process_env,
                dotenv_path,
                ALIGN_ENV_NAMES,
                key_file=key_file_path,
                warn=lambda text: say("NOTE " + text),
            )
            if isinstance(env, Violation):
                return fail(env.message, "invalid_input")
            if isinstance(env, list):
                return fail(missing_key_message(env, key_file_path), "missing_key")
            key = env[_KEY]
            secrets.append(key)
            transcriber = transcriber_factory(key)
        results = []
        total = len(scenes)
        for scene, wav, route in zip(scenes, wavs, routing.routes, strict=True):
            n = scene.ordinal
            if route is not None:
                results.append(route)
                say_scene(say, json_mode, "done", n, total, f"scene {n}/{total} from synth record")
                continue
            if local_aligner is not None and (use_local or n in local_scenes):
                say_scene(say, json_mode, "started", n, total, f"scene {n}/{total} aligning locally")
                outcome = local_aligner(scene, wav)
            else:
                assert transcriber is not None
                say_scene(say, json_mode, "started", n, total, f"scene {n}/{total} transcribing")
                outcome = align_scene(scene, wav, transcriber)
            if isinstance(outcome, str):
                kind = outcome.kind if isinstance(outcome, Failure) else "other"
                status = outcome.status if isinstance(outcome, Failure) else None
                return fail(Failure(f"scene {n}: {outcome}", kind=kind, scene=n, status=status), kind)
            results.append(outcome)
            say_scene(say, json_mode, "done", n, total, f"scene {n}/{total} aligned")
    except KeyboardInterrupt:
        return fail("interrupted", "other")
    finally:
        signals.latch()
        try:
            close = getattr(local_aligner, "close", None)
            if callable(close):
                close()
        finally:
            signals.restore()
    for note in format_notes(results, routing, local=use_local):
        say(note)
    problem = write_timings_file(directory, serialize_timings(results))
    if problem is not None:
        return fail(problem, "other")
    say(format_ok(results, routing, local=use_local, local_voice_scenes=len(local_scenes)))
    return 0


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
