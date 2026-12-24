from scenevoice.cli.progress_arg import add_progress_argument


def add_speak_parser(subparsers) -> None:
    speak = subparsers.add_parser(
        "speak", help="synthesize one short clip to a single WAV file (text argument or stdin)"
    )
    speak.add_argument(
        "text",
        nargs="?",
        default=None,
        help="text to speak (up to 1000 characters; omit or pass '-' to read UTF-8 from stdin)",
    )
    speak.add_argument(
        "--out",
        required=True,
        metavar="FILE",
        help="output WAV file path (atomically overwrites an existing regular file; "
        "refuses directories, symlinks, and the active key file)",
    )
    speak.add_argument(
        "--voice",
        required=True,
        metavar="VOICE",
        help="voice name or ID for the selected --model (same rules as `scenevoice synth`)",
    )
    speak.add_argument(
        "--model",
        required=True,
        metavar="MODEL",
        help="TTS model (required, no default); provider is inferred from it (same rules as `scenevoice synth`)",
    )
    speak.add_argument(
        "--instruction",
        default=None,
        help="delivery style instruction for providers that support it (OpenRouter, local-http; "
        "no default: omit it for no style); "
        "write --instruction=TEXT when TEXT starts with '-'",
    )
    speak.add_argument(
        "--strict-markup",
        action="store_true",
        default=False,
        help="fail preflight if the text uses markup tags unsupported by --model",
    )
    speak.add_argument(
        "--dry-run",
        action="store_true",
        default=False,
        help="run preflight validation and print a JSON summary to stdout without writing files or calling providers",
    )
    add_progress_argument(speak)
