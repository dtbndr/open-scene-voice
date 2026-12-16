"""Argument parser definitions for `scenevoice voices`."""

from __future__ import annotations

import argparse
from typing import Any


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

    design_parser = commands.add_parser(
        "design",
        allow_abbrev=False,
        help="generate a reference voice from a text prompt via local HTTP VoiceDesign",
        description="Synthesize a reference voice from a voice description prompt using a loopback "
        "local HTTP VoiceDesign server, then save it to the voice library or write a preview WAV.",
    )
    design_parser.add_argument(
        "slug",
        nargs="?",
        default=None,
        help="voice slug to save in the voice library (omit when using --out)",
    )
    design_parser.add_argument(
        "--prompt",
        required=True,
        help="voice description prompt for VoiceDesign",
    )
    design_parser.add_argument(
        "--text",
        default=None,
        help="sample text to synthesize (defaults to a built-in ~6 s English sentence)",
    )
    design_parser.add_argument(
        "--out",
        default=None,
        help="write a normalized preview WAV to FILE instead of saving to the voice library",
    )
    design_parser.add_argument(
        "--name",
        default=None,
        help="display name when saving to the voice library (defaults to SLUG)",
    )
    design_parser.add_argument(
        "--model",
        default=None,
        help="override the local HTTP VoiceDesign model",
    )
    design_parser.add_argument(
        "--force",
        action="store_true",
        help="overwrite an existing voice with the same slug",
    )
