import argparse

from scenevoice.synth import is_text_blank, provider_for_model


def check_synth_args(args: argparse.Namespace) -> None:
    """Post-parse step: provider-dependent checks, in the order voice, language, instruction.

    Fails through the synth subparser (usage line, then `scenevoice synth: error: ...`, exit 2).
    """
    spec = provider_for_model(args.model)
    if spec is None:  # unreachable: --model has choices
        return
    error = args.synth_parser.error
    if spec.voices is None or spec.list_voices is not None:
        if is_text_blank(args.voice):
            error("argument --voice: must not be blank")
    elif args.voice not in spec.voices:
        error(
            f"argument --voice: invalid choice: {args.voice!r} (choose from {', '.join(spec.voices)})"
        )
    if args.language is not None and not spec.accepts_language:
        hint = f" ({spec.language_hint})" if spec.language_hint else ""
        error(f"argument --language: not supported with {spec.unsupported_label}{hint}")
    if args.instruction is not None and not spec.accepts_instruction:
        error(f"argument --instruction: not supported with {spec.unsupported_label}")
