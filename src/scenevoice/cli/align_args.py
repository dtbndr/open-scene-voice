from scenevoice.cli.pack_args import _PlanAndDir
from scenevoice.cli.progress_arg import add_progress_argument


def add_align_parser(subparsers) -> None:
    align = subparsers.add_parser(
        "align",
        usage="%(prog)s [-h] [--progress {text,json}] [--aligner {openrouter,local,local-http}] [--dry-run] [PLAN] DIR",
        allow_abbrev=False,
        help="write line_timings.json in DIR from DIR/synth_record.json, local ASR, or hosted transcription",
        description="Writes DIR/line_timings.json. Start times come from DIR/synth_record.json "
        "where the contract allows it, and otherwise from one hosted OpenRouter transcription "
        "call per transcribed scene, which needs OPENROUTER_API_KEY "
        '(from the environment, the key file or .env; see "scenevoice keys"). '
        "With --aligner local those scenes are aligned offline on your computer via the "
        "scenevoice-local companion (requires `scenevoice-local setup`), with no key and no hosted call. "
        "With --aligner local-http those scenes are aligned via your configured loopback "
        "Local HTTP ASR server (SCENEVOICE_LOCAL_HTTP_ASR_URL, or SCENEVOICE_LOCAL_HTTP_URL; "
        "optional model SCENEVOICE_LOCAL_HTTP_ASR_MODEL, default whisper-1) instead, "
        "with no key and no hosted call. Without --aligner, scenes of a Local starter pack route to "
        "scenevoice-local and scenes of a Local HTTP pack route to Local HTTP ASR; "
        "--aligner openrouter transcribes them with one hosted call per scene instead. "
        "Without --aligner, an ElevenLabs scene whose recorded text differs from the plan stops the run; "
        "--aligner local, local-http, or openrouter times it.",
    )
    align.set_defaults(plan=None)
    add_progress_argument(align)
    align.add_argument(
        "--aligner",
        choices=("openrouter", "local", "local-http"),
        default=None,
        help="openrouter transcribes each scene with one hosted call; local aligns each scene offline via "
        "scenevoice-local ASR; local-http aligns each scene via your configured loopback Local HTTP ASR server "
        "(SCENEVOICE_LOCAL_HTTP_ASR_URL or SCENEVOICE_LOCAL_HTTP_URL). "
        "Without the flag, scenes of a local-voice pack route to that pack's local aligner, and an ElevenLabs scene "
        "whose recorded text differs from the plan stops the run.",
    )
    align.add_argument(
        "--dry-run", action="store_true", default=False,
        help="run preflight validation and print a JSON summary to stdout without writing files or calling aligners",
    )
    align.add_argument(
        "paths", nargs="+", action=_PlanAndDir, metavar="[PLAN] DIR",
        help="optional plan JSON file (default: stdin), then the pack folder holding the WAV files in DIR/audio",
    )
