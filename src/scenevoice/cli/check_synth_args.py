import argparse

from scenevoice.synth import MODELS, check_voice, is_text_blank, provider_for_model
from scenevoice.synth.resolved_custom_voice import check_custom_voice_syntax


def check_synth_args(args: argparse.Namespace) -> None:
    """Post-parse step: model validation and provider-dependent checks, in the order model, voice, instruction.

    Fails through the synth subparser (usage line, then `scenevoice synth: error: ...`, exit 2).
    """
    error = args.synth_parser.error
    spec = provider_for_model(args.model)
    if spec is None:
        error(
            f"argument --model: invalid choice: {args.model!r} "
            f"(choose from {', '.join(MODELS)}, or an OpenRouter author/slug model ID)"
        )
        return
    custom_violation = check_custom_voice_syntax(
        args.model, args.voice, supports_cloning=spec.cloning_support_for(args.model)
    )
    if custom_violation is not None:
        error(f"argument --voice: {custom_violation.message.removeprefix('voice ')}")
    if spec.list_voices is not None:
        if is_text_blank(args.voice):
            error("argument --voice: must not be blank")
    else:
        static_voices = spec.static_voices_for(args.model)
        if static_voices is not None:
            if args.voice not in static_voices:
                error(
                    f"argument --voice: invalid choice: {args.voice!r} "
                    f"(choose from {', '.join(static_voices)})"
                )
        else:
            violation = check_voice(args.voice, None)
            if violation is not None:
                error(f"argument --voice: {violation.message.removeprefix('voice ')}")
    if spec.validate_voice is not None:
        violation = spec.validate_voice(args.model, args.voice)
        if violation is not None:
            error(f"argument --voice: {violation.message.removeprefix('voice ')}")
    if args.instruction is not None and not spec.accepts_instruction:
        error(f"argument --instruction: not supported with {spec.unsupported_label}")
