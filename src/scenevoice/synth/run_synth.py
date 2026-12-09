import signal
import threading
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import FrameType

from scenevoice.progress import Failure, failure_kind
from scenevoice.synth.check_elevenlabs_options import check_unsupported_options
from scenevoice.synth.check_instruction import check_instruction
from scenevoice.synth.check_language import check_language
from scenevoice.synth.check_model import check_model
from scenevoice.synth.check_voice import check_voice
from scenevoice.synth.defaults import DEFAULT_LANGUAGE
from scenevoice.synth.final_ok_text import final_ok_text
from scenevoice.synth.make_record_hook import make_record_hook
from scenevoice.synth.make_scene_event import make_scene_event
from scenevoice.synth.make_synth_say import make_synth_say
from scenevoice.synth.models import MODELS
from scenevoice.synth.provider import Provider, ProviderError, ProviderFactory
from scenevoice.synth.provider_registry import HF_TTS, provider_for_model
from scenevoice.synth.record_settings import RecordSettings
from scenevoice.synth.run_preflight import run_preflight
from scenevoice.synth.serialize_record import serialize_record
from scenevoice.synth.synth_scenes import synth_scenes
from scenevoice.synth.write_record_file import write_record_file
from scenevoice.tools.settings import HF_TTS_MODEL, SETTING_NAMES, resolve_setting


class _SynthStopSignals:
    """Main-thread stop-signal guard (`SIGINT`, `SIGTERM`, Windows `SIGBREAK`) for clean provider teardown."""

    def __init__(self) -> None:
        self._previous: dict[signal.Signals, object] = {}
        self._latched = False

    def install(self) -> None:
        if threading.current_thread() is not threading.main_thread():
            return
        sigs: list[signal.Signals] = [signal.SIGINT, signal.SIGTERM]
        if hasattr(signal, "SIGBREAK"):
            sigs.append(signal.SIGBREAK)
        for sig in sigs:
            self._previous[sig] = signal.signal(sig, self._on_signal)

    def latch(self) -> None:
        if not self._previous:
            return
        self._latched = True
        for sig in self._previous:
            signal.signal(sig, self._ignore)

    def restore(self) -> None:
        for sig, prev in self._previous.items():
            if prev is not None:
                signal.signal(sig, prev)  # type: ignore[arg-type]
        self._previous.clear()

    def _on_signal(self, signum: int, frame: FrameType | None) -> None:
        if self._latched:
            return
        self.latch()
        raise KeyboardInterrupt

    def _ignore(self, signum: int, frame: FrameType | None) -> None:
        return None


def run_synth(
    plan_path: str | Path | None,
    stdin,
    process_env: Mapping[str, str],
    dotenv_path: str | Path,
    out_dir: str | Path,
    voice: str,
    model: str,
    language: str | None,
    instruction: str | None,
    provider_factory: ProviderFactory,
    stderr,
    scene: int | Sequence[int] | None = None,
    key_file_path: str | Path | None = None,
    progress_mode: str = "text",
) -> int:
    """Run the offline synth core; returns 0 on success, 1 on any failure. Never writes stdout."""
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
    model_ref: str | None = None
    effective_env: Mapping[str, str] = process_env
    if spec is HF_TTS:
        resolved_model = resolve_setting(HF_TTS_MODEL, process_env)
        if resolved_model.value is None:
            return fail(resolved_model.problem or f"{HF_TTS_MODEL} is not set", "invalid_input")
        model_ref = resolved_model.value
        effective_env = {**process_env, HF_TTS_MODEL: model_ref}
    if spec.check_ready is not None:  # a local provider must be usable before voice membership or any output file
        not_ready = spec.check_ready(effective_env, model)
        if not_ready is not None:
            return fail(not_ready, "invalid_input")
    voices = spec.voices_for(effective_env)
    violation = check_voice(voice, voices, spec.voice_error_for(voices))
    if violation is None:
        violation = check_unsupported_options(spec, language, instruction)
    if not spec.accepts_language:
        language = None
    elif language is None:
        language = DEFAULT_LANGUAGE
    if violation is None and language is not None:
        violation = check_language(language)
    if violation is None and spec.accepts_instruction and instruction is not None:
        violation = check_instruction(instruction)
    if violation is not None:
        return fail(violation.message, "invalid_input")
    secret_name = spec.secret_env_name
    if secret_name:
        secrets.append(process_env.get(secret_name))

    def body_check(scenes):
        return spec.check_body_limit(scenes, model)

    settings = RecordSettings(voice, model, language, instruction, model_ref=model_ref)

    def note(text: str) -> None:
        say("NOTE " + text)

    prepared = run_preflight(
        plan_path, stdin, effective_env, dotenv_path, out_dir, scene,
        spec=spec, body_check=body_check, settings=settings, note=note,
        key_file_path=key_file_path, model=model, check_ready=False,
    )  # fmt: skip
    if isinstance(prepared, str):
        return fail(prepared, "invalid_input")  # a Failure (missing key) keeps its own kind
    if secret_name:
        secrets.append(prepared.env.get(secret_name))
    record_hook = None
    if scene is None:  # full run: empty record first, then one rewrite per scene (D8, D9)
        written = write_record_file(out_dir, serialize_record([]))
        if written is not None:
            return fail(written, "invalid_input")
        record_hook = make_record_hook(out_dir, settings, [])
    else:  # scene mode: the parsed entries stay in memory; the record is never re-read (D12)
        record_hook = make_record_hook(out_dir, settings, prepared.entries)
    # A keyless provider gets only safe runtime paths and resolved tool settings.
    factory_env = prepared.env if spec.env_names else _keyless_factory_env(effective_env)
    provider: Provider | None = None
    signals = _SynthStopSignals()
    signals.install()
    try:
        try:
            if spec.env_names:
                provider = provider_factory(factory_env, model)
            else:
                provider = provider_factory(factory_env, model, directory=out_dir)
        except ProviderError as error:
            kind = error.kind or failure_kind("tts", error.status, transport=error.transport)
            return fail(Failure(str(error), kind, status=error.status), "other")
        failure = synth_scenes(
            prepared.scenes, instruction, voice, language, out_dir, provider,
            (lambda text: None) if json_mode else say, prepared.total,
            plan=prepared.plan, record_hook=record_hook,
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
    "SCENEVOICE_TOOLS_FILE",
    "HF_HOME",
    "HF_HUB_CACHE",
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
