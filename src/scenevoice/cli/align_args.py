from scenevoice.cli.pack_args import _PlanAndDir
from scenevoice.cli.progress_arg import add_progress_argument


def add_align_parser(subparsers) -> None:
    align = subparsers.add_parser(
        "align",
        usage="%(prog)s [-h] [--progress {text,json}] [--aligner {openrouter,local}] [PLAN] DIR",
        allow_abbrev=False,
        help="write line_timings.json in DIR from DIR/synth_record.json or hosted transcription",
        description="Writes DIR/line_timings.json. Start times come from DIR/synth_record.json "
        "where the contract allows it, and otherwise from one hosted OpenRouter transcription "
        "call per transcribed scene, which needs OPENROUTER_API_KEY "
        '(from the environment, the key file or .env; see "scenevoice keys"). '
        "With --aligner local those scenes are aligned on this computer instead, "
        "with no key and no network. Without --aligner, scenes of a Piper, Hugging Face TTS or Local HTTP pack are aligned on this "
        "computer; --aligner openrouter transcribes them with one hosted call per scene instead. "
        "Without --aligner, an ElevenLabs scene whose recorded text differs from the plan stops the run; "
        "--aligner local or openrouter times it. "
        "Aligning on this computer needs whisper-cli and its model, which you install yourself "
        '(see "scenevoice tools").',
    )
    align.set_defaults(plan=None)
    add_progress_argument(align)
    align.add_argument(
        "--aligner",
        choices=("openrouter", "local"),
        default=None,
        help="openrouter transcribes each scene with one hosted call; local transcribes it on this computer "
        "with whisper-cli and matches the words to the script text. Without the flag, scenes "
        "of a local-voice pack align on this computer, and an ElevenLabs scene whose recorded text differs "
        "from the plan stops the run.",
    )
    align.add_argument(
        "paths", nargs="+", action=_PlanAndDir, metavar="[PLAN] DIR",
        help="optional plan JSON file (default: stdin), then the pack folder holding the WAV files in DIR/audio",
    )
