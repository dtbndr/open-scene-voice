import argparse

from scenevoice.cli.progress_arg import add_progress_argument
from scenevoice.synth import DEFAULT_LANGUAGE, MODELS, VOICES, is_text_blank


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
        help="voice: with a Gemini model, one of the 30 prebuilt voices, exact match: "
        f"{', '.join(VOICES)}; with an ElevenLabs model, an ElevenLabs voice ID instead "
        "(checked only as non-blank); with a Kokoro model, an English voice name (af_*, am_*, bf_* or bm_*) "
        "cached for hexgrad/Kokoro-82M, exact match; with a Piper model, an English voice name (en_*) "
        "from SCENEVOICE_PIPER_VOICES_DIR, exact match; "
        "with a Qwen model, one of the 9 Qwen voices (serena, vivian, uncle_fu, ryan, aiden, ono_anna, sohee, eric, dylan), "
        "exact match",
    )
    synth.add_argument(
        "--model", required=True, choices=MODELS,
        help="TTS model (required, no default); the provider is inferred from it: "
        "gemini-3.8-flash-tts and gemini-3.8-flash-lite-tts use Vertex, "
        "eleven_flash_v2_5 and eleven_v4 use ElevenLabs, "
        "kokoro runs on this computer (no key; uses your installed kokoro and cached hexgrad/Kokoro-82M voices), "
        "piper runs on this computer (no key; uses your installed piper and SCENEVOICE_PIPER_VOICES_DIR), "
        "qwen3-tts-customvoice runs on this computer (no key; uses your installed mlx_audio.tts.generate "
        "and SCENEVOICE_QWEN_MODEL)",
    )
    synth.add_argument(
        "--language", default=None, type=_not_blank,
        help=f"language code, Gemini models only (default for a Gemini model: {DEFAULT_LANGUAGE})",
    )
    synth.add_argument(
        "--instruction", default=None, type=_not_blank,
        help="delivery style instruction, Gemini models only (no default: omit it for no style); "
        "write --instruction=TEXT when TEXT starts with '-'",
    )
    synth.add_argument(
        "--scene", type=int, default=None, metavar="N",
        help="regenerates only scene N with one provider call and replaces DIR/audio/NNN.wav; "
        "--out and DIR/audio must already exist; pass the original --voice, --model, --language "
        "and --instruction again (they are checked against DIR/synth_record.json)",
    )
    add_progress_argument(synth)
    synth.set_defaults(synth_parser=synth)
