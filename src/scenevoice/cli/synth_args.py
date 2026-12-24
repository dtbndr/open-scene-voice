import argparse

from scenevoice.cli.progress_arg import add_progress_argument
from scenevoice.synth import is_text_blank


def _not_blank(value: str) -> str:
    if is_text_blank(value):
        raise argparse.ArgumentTypeError("must not be blank")
    return value


def add_synth_parser(subparsers) -> None:
    synth = subparsers.add_parser(
        "synth", help="synthesize one WAV per scene from a plan (plan JSON on stdin or PLAN)"
    )
    synth.add_argument("plan", nargs="?", default=None, help="plan JSON file (default: stdin)")
    synth.add_argument("--out", required=True, help="output directory DIR; the WAV files are written to DIR/audio")
    synth.add_argument(
        "--voice", required=True, metavar="VOICE",
        help="voice: with google/gemini-3.8-flash-tts or google/gemini-3.8-flash-lite-tts on OpenRouter, "
        "one of the 30 prebuilt Gemini voices (default in Web UI: Leda); "
        "with fish-audio/s3-pro on OpenRouter, custom:<slug> from `scenevoice voices`; "
        "with another OpenRouter author/slug model, either a voice name accepted by that model "
        "(checked as non-blank) or custom:<slug> from `scenevoice voices`; "
        "with deepgram-aura-2, an aura-2-* voice slug (e.g. aura-2-thalia-en); "
        "with deepgram-flux, a flux-* voice slug (e.g. flux-haley-en); "
        "with an ElevenLabs model, an ElevenLabs voice ID (checked only as non-blank) "
        "or custom:<slug> from `scenevoice voices`; "
        "with a Local starter model (local-kokoro, local-kitten, local-piper, local-custom), "
        "one of the speakers discovered for that model by scenevoice-local; "
        "with local-pocket (or a cloning local-custom model), custom:<slug> from `scenevoice voices`; "
        "with local-http, either a pre-built voice name accepted by your server (checked only as non-blank) "
        "or custom:<slug> from `scenevoice voices`",
    )
    synth.add_argument(
        "--model", required=True, metavar="MODEL",
        help="TTS model (required, no default); the provider is inferred from it: "
        "google/gemini-3.8-flash-tts, google/gemini-3.8-flash-lite-tts, fish-audio/s3-pro, "
        "or any OpenRouter author/slug TTS model ID use OpenRouter (OPENROUTER_API_KEY), "
        "deepgram-aura-2 and deepgram-flux use Deepgram (DEEPGRAM_API_KEY), "
        "eleven_flash_v2_5 and eleven_v4 use ElevenLabs, "
        "local-kokoro, local-kitten, local-piper, local-pocket and local-custom run offline on this computer "
        "via the scenevoice-local companion (local-custom uses SCENEVOICE_LOCAL_TTS_MODEL), "
        "local-http posts to your loopback server at SCENEVOICE_LOCAL_HTTP_URL "
        "(SceneVoice sends no saved API keys, makes no direct hosted call, and posts only to loopback; "
        "you verify what your server runs and whether it charges; optional model name via SCENEVOICE_LOCAL_HTTP_MODEL)",
    )
    synth.add_argument(
        "--instruction", default=None, type=_not_blank,
        help="delivery style instruction for providers that support it (OpenRouter, local-http; "
        "no default: omit it for no style); "
        "write --instruction=TEXT when TEXT starts with '-'",
    )
    synth.add_argument(
        "--scene", action="append", type=int, default=None, metavar="N",
        help="regenerates only scene N with one provider call and replaces DIR/audio/NNN.wav "
        "(repeatable: --scene 1 --scene 3); "
        "--out and DIR/audio must already exist; pass the original --voice, --model "
        "and --instruction again (they are checked against DIR/synth_record.json)",
    )
    synth.add_argument(
        "--strict-markup", action="store_true", default=False,
        help="fail preflight if any target scene uses markup tags unsupported by --model",
    )
    synth.add_argument(
        "--dry-run", action="store_true", default=False,
        help="run preflight validation and print a JSON summary to stdout without writing files or calling providers",
    )
    add_progress_argument(synth)
    synth.set_defaults(synth_parser=synth)
