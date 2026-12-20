"""Argument parser definitions for `scenevoice voices`."""

from __future__ import annotations

import argparse
from typing import Any

from scenevoice.cli.progress_arg import add_progress_argument


def add_voices_parser(subparsers: argparse._SubParsersAction[Any]) -> None:
    voices = subparsers.add_parser(
        "voices",
        allow_abbrev=False,
        help="manage your local voice library",
        description="Manage reusable reference voices stored in your per-user voice library.",
    )
    commands = voices.add_subparsers(dest="voices_command", required=True)

    commands.add_parser(
        "list",
        allow_abbrev=False,
        help="list saved voices as JSON",
        description="Print all saved voices as a JSON array on standard output.",
    )

    add_parser = commands.add_parser(
        "add",
        allow_abbrev=False,
        help="add a reference WAV to the voice library",
        description="Validate, normalize to 24 kHz mono WAV, and save a reference voice. "
        "Prints the saved voice record as JSON on standard output.",
    )
    add_parser.add_argument(
        "slug",
        help="voice slug (1-64 lowercase ASCII letters, digits, or internal hyphens)",
    )
    add_parser.add_argument(
        "wav_path",
        help="path to a reference WAV file (1.5-30 seconds)",
    )
    add_parser.add_argument(
        "--name",
        default=None,
        help="display name (defaults to SLUG)",
    )
    add_parser.add_argument(
        "--transcript",
        default=None,
        help="optional reference transcript text",
    )
    add_parser.add_argument(
        "--source",
        choices=("upload", "record", "design"),
        default="upload",
        help="voice provenance source (default: upload)",
    )
    add_parser.add_argument(
        "--design-prompt",
        default=None,
        help="optional voice design prompt metadata",
    )
    add_parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing voice with the same slug",
    )

    show_parser = commands.add_parser(
        "show",
        allow_abbrev=False,
        help="print one voice record as JSON",
        description="Print metadata for one saved voice as JSON on standard output.",
    )
    show_parser.add_argument("slug", help="voice slug to show")

    remove_parser = commands.add_parser(
        "remove",
        allow_abbrev=False,
        help="remove a voice from the library",
        description="Delete a saved voice and its reference audio from the voice library.",
    )
    remove_parser.add_argument("slug", help="voice slug to remove")
    remove_parser.add_argument(
        "--delete-remote",
        action="store_true",
        help="also delete the linked remote ElevenLabs voice before removing locally",
    )
    add_progress_argument(remove_parser)

    design_parser = commands.add_parser(
        "design",
        allow_abbrev=False,
        help="generate a reference voice from a text prompt via local HTTP or ElevenLabs VoiceDesign",
        description="Synthesize a reference voice from a voice description prompt using a loopback "
        "local HTTP VoiceDesign server or ElevenLabs Voice Design.",
    )
    design_parser.add_argument(
        "slug",
        nargs="?",
        default=None,
        help="voice slug to save in the voice library (omit when using --out or --out-dir)",
    )
    design_parser.add_argument(
        "--provider",
        choices=("local-http", "elevenlabs"),
        default="local-http",
        help="Voice Design provider (default: local-http)",
    )
    design_parser.add_argument(
        "--prompt",
        required=True,
        help="voice description prompt for VoiceDesign",
    )
    design_parser.add_argument(
        "--text",
        default=None,
        help="sample text to synthesize (defaults to built-in sentence for local-http, auto-generated for elevenlabs)",
    )
    design_parser.add_argument(
        "--out",
        default=None,
        help="write a normalized preview WAV to FILE instead of saving to the voice library (local-http only)",
    )
    design_parser.add_argument(
        "--out-dir",
        default=None,
        help="write preview WAVs and design.json manifest to DIR (elevenlabs only)",
    )
    design_parser.add_argument(
        "--save-remote",
        action="store_true",
        help="also save preview 1 as a permanent ElevenLabs voice and link it (elevenlabs + SLUG only)",
    )
    design_parser.add_argument(
        "--name",
        default=None,
        help="display name when saving to the voice library (defaults to SLUG)",
    )
    design_parser.add_argument(
        "--model",
        default=None,
        help="override the VoiceDesign model",
    )
    design_parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing voice with the same slug",
    )
    add_progress_argument(design_parser)

    save_design_parser = commands.add_parser(
        "save-design",
        allow_abbrev=False,
        help="save a picked ElevenLabs Voice Design preview to the voice library",
        description="Verify a preview WAV from a design directory, create the remote ElevenLabs voice, "
        "and save the voice locally with its ElevenLabs link.",
    )
    save_design_parser.add_argument("slug", help="voice slug to save in the voice library")
    save_design_parser.add_argument(
        "design_dir",
        help="directory containing design.json and preview WAVs",
    )
    save_design_parser.add_argument(
        "--pick",
        type=int,
        required=True,
        help="1-based preview index from design.json to save",
    )
    save_design_parser.add_argument(
        "--provider",
        choices=("elevenlabs",),
        default="elevenlabs",
        help="remote provider (default: elevenlabs)",
    )
    save_design_parser.add_argument(
        "--name",
        default=None,
        help="display name when saving to the voice library (defaults to SLUG)",
    )
    save_design_parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing unlinked voice with the same slug",
    )
    add_progress_argument(save_design_parser)

    upload_parser = commands.add_parser(
        "upload",
        allow_abbrev=False,
        help="upload a local reference voice to ElevenLabs Instant Voice Cloning",
        description="Upload a saved local voice's reference.wav to ElevenLabs IVC and link the remote voice ID.",
    )
    upload_parser.add_argument("slug", help="voice slug to upload")
    upload_parser.add_argument(
        "--provider",
        choices=("elevenlabs",),
        default="elevenlabs",
        help="remote provider (default: elevenlabs)",
    )
    upload_parser.add_argument(
        "--name",
        default=None,
        help="remote voice display name (defaults to the saved voice's name)",
    )
    upload_parser.add_argument(
        "--remove-background-noise",
        action="store_true",
        help="enable ElevenLabs background noise removal during IVC upload",
    )
    add_progress_argument(upload_parser)

    unlink_parser = commands.add_parser(
        "unlink",
        allow_abbrev=False,
        help="unlink a voice from its remote ElevenLabs voice ID",
        description="Remove the ElevenLabs voice link from voice.json, optionally deleting the remote voice first.",
    )
    unlink_parser.add_argument("slug", help="voice slug to unlink")
    unlink_parser.add_argument(
        "--provider",
        choices=("elevenlabs",),
        default="elevenlabs",
        help="remote provider (default: elevenlabs)",
    )
    unlink_parser.add_argument(
        "--delete-remote",
        action="store_true",
        help="delete the remote ElevenLabs voice before clearing the local link",
    )
    add_progress_argument(unlink_parser)
