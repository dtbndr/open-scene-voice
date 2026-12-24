import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from scenevoice.keys.missing_key_message import missing_key_message
from scenevoice.markup import (
    MarkupError,
    SpokenSegment,
    SynthSegment,
    compile_segments,
    parse_markup,
    strip_nodes,
    supports_native_pauses,
)
from scenevoice.progress import Failure
from scenevoice.synth.audio_dir import AUDIO_DIR
from scenevoice.synth.audio_rel_path import audio_rel_path
from scenevoice.synth.check_audio_dir_full import check_audio_dir_full
from scenevoice.synth.check_audio_dir_scene import check_audio_dir_scene
from scenevoice.synth.check_limits import check_limits
from scenevoice.synth.check_out_dir_exists import check_out_dir_exists
from scenevoice.synth.check_out_path import check_out_path
from scenevoice.synth.check_record_path import check_record_path
from scenevoice.synth.check_scene import check_scene
from scenevoice.synth.check_scene_target import check_scene_target
from scenevoice.synth.find_collisions import find_collisions
from scenevoice.synth.load_plan import load_plan
from scenevoice.synth.load_record import load_record
from scenevoice.synth.pause_stitch import (
    check_stitched_silence_budget,
    spoken_segment_count,
)
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.preflight_result import PreflightResult
from scenevoice.synth.prepare_out_dir import prepare_out_dir
from scenevoice.synth.probe_out_dir import probe_out_dir
from scenevoice.synth.provider_registry import ELEVENLABS, BodyCheck, ProviderSpec
from scenevoice.synth.read_plan_input import read_plan_input
from scenevoice.synth.record_entry import RecordEntry
from scenevoice.synth.record_settings import RecordSettings
from scenevoice.synth.regen_notes import missing_entry_note, missing_record_note
from scenevoice.synth.resolve_env import resolve_env
from scenevoice.synth.settings_mismatch import settings_mismatch
from scenevoice.synth.wav_name import wav_name
from scenevoice.validation import Violation


def _text(violation: Violation) -> str:
    suffix = f" (line {violation.line})" if violation.line is not None else ""
    return violation.message + suffix


def _strict_markup_failure(
    model: str, target_unsupported: Sequence[tuple[int, tuple[str, ...]]]
) -> Failure:
    if len(target_unsupported) == 1:
        ordinal, tags = target_unsupported[0]
        return Failure(
            f"scene {ordinal}: unsupported markup for {model}: {', '.join(tags)}",
            "invalid_input",
            scene=ordinal,
        )
    details = "; ".join(
        f"scene {ordinal} ({', '.join(tags)})" for ordinal, tags in target_unsupported
    )
    return Failure(
        f"unsupported markup for {model}: {details}",
        "invalid_input",
        scene=None,
    )


def _markup_strip_note(ordinal: int, model: str, tags: tuple[str, ...]) -> str:
    label = "tag" if len(tags) == 1 else "tags"
    return f"scene {ordinal}: {model} does not support markup {label} {', '.join(tags)}; stripped"


def _pause_split_note(ordinal: int, count: int, model: str) -> str:
    return f"scene {ordinal}: pause synthesis splits into {count} hosted requests for {model}"


def _emit_markup_notes(
    target_scenes: Sequence[PlanScene],
    effective_model: str,
    unsupported_by_ordinal: Mapping[int, tuple[str, ...]],
    segments_by_ordinal: Mapping[int, tuple[SynthSegment, ...]],
    is_hosted: bool,
    note: Callable[[str], None],
) -> None:
    for s in target_scenes:
        tags = unsupported_by_ordinal[s.ordinal]
        if tags:
            note(_markup_strip_note(s.ordinal, effective_model, tags))
        if is_hosted:
            count = spoken_segment_count(segments_by_ordinal[s.ordinal])
            if count > 1:
                note(_pause_split_note(s.ordinal, count, effective_model))


def _normalize_scenes(scene: int | Sequence[int] | None) -> tuple[int, ...] | None | str:
    if scene is None:
        return None
    if isinstance(scene, bool):
        return "--scene must be a positive integer"
    if isinstance(scene, int):
        return (scene,)
    if isinstance(scene, (str, bytes)):
        return "--scene must be a positive integer"
    items = list(scene)
    if not items:
        return "--scene must specify at least one scene"
    for item in items:
        if isinstance(item, bool) or not isinstance(item, int):
            return "--scene must be a positive integer"
    if len(set(items)) != len(items):
        return "--scene ordinals must not be duplicated"
    return tuple(sorted(items))


def run_preflight(
    plan_path: str | Path | None,
    stdin,
    process_env: Mapping[str, str],
    dotenv_path: str | Path,
    out_dir: str | Path,
    scene: int | Sequence[int] | None = None,
    *,
    spec: ProviderSpec = ELEVENLABS,
    body_check: BodyCheck | None = None,
    settings: RecordSettings | None = None,
    note: Callable[[str], None] = lambda text: None,
    key_file_path: str | Path | None = None,
    model: str = "",
    check_ready: bool = True,
    strict_markup: bool = False,
    dry_run: bool = False,
) -> PreflightResult | str:
    """Contract steps 1-7 in order; the first failure returns its message (no prefix, no key values).

    Only the scene-mode settings mismatch echoes values: the recorded and passed voice, model
    and instruction.
    """
    if plan_path is None:
        try:
            interactive = stdin.isatty()
        except (AttributeError, ValueError):
            return "no PLAN given and stdin is not readable"
        if interactive:
            return "no PLAN given and stdin is a terminal"
    data = read_plan_input(plan_path, stdin)
    if isinstance(data, Violation):
        return _text(data)
    raw_scenes = load_plan(data)
    if isinstance(raw_scenes, Violation):
        return _text(raw_scenes)
    effective_model = model or (settings.model if settings else spec.models[0])
    native_pauses = supports_native_pauses(effective_model)
    scenes: list[PlanScene] = []
    stripped_scenes: list[PlanScene] = []
    segments_by_ordinal: dict[int, tuple[SynthSegment, ...]] = {}
    unsupported_by_ordinal: dict[int, tuple[str, ...]] = {}
    for item in raw_scenes:
        parsed = parse_markup(item.body)
        if isinstance(parsed, MarkupError):
            return Failure(f"scene {item.ordinal}: {parsed.message}", "invalid_input", scene=item.ordinal)
        compiled = compile_segments(parsed, effective_model)
        budget = check_stitched_silence_budget(compiled.segments)
        if budget is not None:
            return Failure(f"scene {item.ordinal}: {budget.message}", "invalid_input", scene=item.ordinal)
        stripped = strip_nodes(parsed)
        if native_pauses:
            first = compiled.segments[0]
            assert isinstance(first, SpokenSegment)
            scene_body = first.text
        else:
            scene_body = stripped
        scenes.append(PlanScene(item.ordinal, item.title, scene_body))
        stripped_scenes.append(PlanScene(item.ordinal, item.title, stripped))
        segments_by_ordinal[item.ordinal] = compiled.segments
        unsupported_by_ordinal[item.ordinal] = compiled.unsupported_tags
    stripped_plan = tuple(stripped_scenes)
    limit = check_limits(scenes, body_check=body_check)
    if limit is not None:
        return _text(limit)
    requested = _normalize_scenes(scene)
    if isinstance(requested, str):
        return requested
    if requested is not None:
        for ordinal in requested:
            out_of_range = check_scene(ordinal, len(scenes))
            if out_of_range is not None:
                return _text(out_of_range)
    requested_set = set(requested) if requested is not None else None
    target_unsupported = [
        (s.ordinal, unsupported_by_ordinal[s.ordinal])
        for s in scenes
        if (requested_set is None or s.ordinal in requested_set) and unsupported_by_ordinal[s.ordinal]
    ]
    if strict_markup and target_unsupported:
        return _strict_markup_failure(effective_model, target_unsupported)
    env: dict[str, str] | list[str] | Violation = {}
    if spec.env_names:  # a keyless provider never opens the key file or .env
        env = resolve_env(
            process_env, dotenv_path, spec.env_names, key_file=key_file_path, warn=note
        )
    if isinstance(env, Violation):
        return _text(env)
    if isinstance(env, list):
        return Failure(missing_key_message(env, key_file_path), "missing_key")
    if check_ready and spec.check_ready is not None:  # a local provider must be usable before any file is written
        not_ready = spec.check_ready(process_env, effective_model)
        if not_ready is not None:
            return not_ready
    if requested is not None:
        # Scene mode: --out, DIR/audio, every target, the record path, the record (with settings), then the probe.
        assert requested_set is not None
        selected = [s for s in scenes if s.ordinal in requested_set]
        for check in (
            lambda: check_out_dir_exists(out_dir),
            lambda: check_audio_dir_scene(out_dir),
        ):
            violation = check()
            if violation is not None:
                return _text(violation)
        for ordinal in requested:
            violation = check_scene_target(out_dir, ordinal)
            if violation is not None:
                return _text(violation)
        violation = check_record_path(out_dir)
        if violation is not None:
            return _text(violation)
        entries: tuple[RecordEntry, ...] = ()
        if settings is not None:
            loaded = load_record(Path(out_dir))
            if isinstance(loaded, Violation):
                return _text(loaded)
            fail_closed = settings.voice.startswith("custom:") or (
                loaded is not None and any(e.voice.startswith("custom:") for e in loaded)
            )
            if loaded is None:
                if fail_closed:
                    return (
                        "synth_record.json is missing; cannot verify voice provenance "
                        "for --scene regeneration (re-run a full synth)"
                    )
                note(missing_record_note(requested[0]))
            elif not loaded and fail_closed:
                return (
                    "synth_record.json has no recorded scenes; cannot verify voice provenance "
                    "for --scene regeneration (re-run a full synth)"
                )
            else:
                entries = loaded
                by_ordinal = {e.ordinal: e for e in entries}
                if fail_closed:
                    for ordinal in requested:
                        recorded = by_ordinal.get(ordinal)
                        if recorded is not None:
                            mismatch = settings_mismatch(ordinal, recorded, settings)
                            if mismatch is not None:
                                return mismatch
                        elif (Path(out_dir) / AUDIO_DIR / wav_name(ordinal)).exists():
                            return (
                                f"{audio_rel_path(ordinal)} exists on disk without a "
                                "synth_record.json entry; cannot verify voice provenance "
                                "(re-run a full synth)"
                            )
                        else:
                            for existing in entries:
                                mismatch = settings_mismatch(existing.ordinal, existing, settings)
                                if mismatch is not None:
                                    return mismatch
                else:
                    for ordinal in requested:
                        recorded = by_ordinal.get(ordinal)
                        if recorded is not None:
                            mismatch = settings_mismatch(ordinal, recorded, settings)
                            if mismatch is not None:
                                return mismatch
                    for ordinal in requested:
                        if ordinal not in by_ordinal:
                            note(missing_entry_note(ordinal))
        if not dry_run:
            unwritable = probe_out_dir(Path(out_dir) / AUDIO_DIR)
            if unwritable is not None:
                return _text(unwritable)
        _emit_markup_notes(
            selected,
            effective_model,
            unsupported_by_ordinal,
            segments_by_ordinal,
            bool(spec.env_names),
            note,
        )
        selected_segments = {s.ordinal: segments_by_ordinal[s.ordinal] for s in selected}
        selected_unsupported = {
            s.ordinal: unsupported_by_ordinal[s.ordinal]
            for s in selected
            if unsupported_by_ordinal[s.ordinal]
        }
        return PreflightResult(
            selected,
            env,
            len(scenes),
            entries,
            plan=stripped_plan,
            scene_segments=selected_segments,
            unsupported_markup=selected_unsupported,
        )
    not_dir = check_out_path(out_dir)
    if not_dir is not None:
        return _text(not_dir)
    if dry_run and not os.path.exists(out_dir) and os.path.islink(out_dir):
        return "--out exists and is not a directory"
    bad_audio = check_audio_dir_full(out_dir)
    if bad_audio is not None:
        return _text(bad_audio)
    taken = find_collisions(out_dir, [s.ordinal for s in scenes])
    if taken:
        return "output already exists: " + ", ".join(audio_rel_path(n) for n in taken)
    bad_record = check_record_path(out_dir)
    if bad_record is not None:
        return _text(bad_record)
    if not dry_run:
        prepared = prepare_out_dir(Path(out_dir) / AUDIO_DIR)
        if prepared is not None:
            return _text(prepared)
    _emit_markup_notes(
        scenes,
        effective_model,
        unsupported_by_ordinal,
        segments_by_ordinal,
        bool(spec.env_names),
        note,
    )
    all_unsupported = {
        s.ordinal: unsupported_by_ordinal[s.ordinal]
        for s in scenes
        if unsupported_by_ordinal[s.ordinal]
    }
    return PreflightResult(
        scenes,
        env,
        len(scenes),
        plan=stripped_plan,
        scene_segments=segments_by_ordinal,
        unsupported_markup=all_unsupported,
    )
