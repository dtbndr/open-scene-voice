"""Offline drift and safety checks for public SceneVoice skills under skills/.

Pins P1 public skill contracts (valid YAML frontmatter, CLI parser parity,
portable markup tag coverage, curated model catalog coverage, canonical GitHub
doc links) and P0 named security criteria (paid call without confirm, key leak).
Uses Python stdlib only (pyyaml is not a dependency).
"""

from __future__ import annotations

import argparse
import re
import shlex
from pathlib import Path

import pytest
from paths_helper import REPO_ROOT as ROOT

from scenevoice.cli.main import _build_parser
from scenevoice.markup.parse import (
    DELIVERY_SPANS,
    PAUSE_PRESETS,
    VOCAL_CUES,
    MarkupError,
    parse_markup,
)
from scenevoice.synth.models import MODELS
from scenevoice.synth.provider_registry import provider_for_model

SCRIPT_SKILL = ROOT / "skills" / "scenevoice-script" / "SKILL.md"
PRODUCE_SKILL = ROOT / "skills" / "scenevoice-produce" / "SKILL.md"
ALL_SKILLS = (SCRIPT_SKILL, PRODUCE_SKILL)

DOCS_BASE = "https://github.com/dtbndr/open-scene-voice/blob/main/docs"
SCRIPT_FORMAT_URL = f"{DOCS_BASE}/script-format.md"
CLI_DOC_URL = f"{DOCS_BASE}/cli.md"

_FENCED_RE = re.compile(r"^```[^\n]*\n(.*?)\n```[ \t]*$", re.DOTALL | re.MULTILINE)
_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_TAG_RE = re.compile(r"(?<!\\)\{\{([^{}\n]*)\}\}")
_MODEL_LIKE_RE = re.compile(
    r"(?<![A-Za-z0-9_./-])("
    r"(?:google|fish-audio)/[A-Za-z0-9._:-]+"
    r"|deepgram-[a-z0-9-]+"
    r"|eleven_[a-z0-9_]+"
    r"|local-[a-z0-9-]+"
    r")(?![A-Za-z0-9_./-])"
)


def _parse_frontmatter(text: str) -> dict[str, str]:
    """Parse minimal flat YAML frontmatter (key: value) using stdlib only."""
    assert text.startswith("---\n"), "SKILL.md must start with YAML frontmatter delimiter '---'"
    end = text.find("\n---\n", 4)
    if end == -1:
        assert text.endswith("\n---"), "SKILL.md YAML frontmatter missing closing '---'"
        block = text[4:-4]
    else:
        block = text[4:end]
    result: dict[str, str] = {}
    for raw_line in block.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        assert ":" in line, f"Malformed YAML frontmatter line: {raw_line!r}"
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        assert key and key not in result, f"Invalid or duplicate frontmatter key: {key!r}"
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        result[key] = value
    return result


def _subparser_map(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def _option_strings(parser: argparse.ArgumentParser) -> set[str]:
    return {opt for action in parser._actions for opt in action.option_strings}


def _extract_cli_invocations(text: str) -> list[list[str]]:
    """Extract `scenevoice ...` command token lists from fenced blocks and inline code."""
    snippets: list[str] = []
    for block in _FENCED_RE.findall(text):
        for line in block.splitlines():
            stripped = line.strip()
            if stripped.startswith("#") or not stripped:
                continue
            for segment in re.split(r"\s*(?:\||&&|;)\s*", stripped):
                seg = segment.strip()
                if seg.startswith("scenevoice "):
                    snippets.append(seg)
    without_fences = _FENCED_RE.sub("", text)
    for inline in _INLINE_CODE_RE.findall(without_fences):
        seg = inline.strip()
        if seg.startswith("scenevoice "):
            snippets.append(seg)
    invocations: list[list[str]] = []
    for snippet in snippets:
        tokens = shlex.split(snippet)
        if tokens and tokens[0] == "scenevoice" and len(tokens) >= 2:
            invocations.append(tokens[1:])
    return invocations


@pytest.mark.parametrize("skill_path", ALL_SKILLS, ids=lambda p: p.parent.name)
def test_skill_frontmatter_has_valid_name_and_description(skill_path: Path):
    """P1 public skill contract: each skill has valid YAML frontmatter with matching name and description."""
    assert skill_path.is_file(), f"Missing skill file: {skill_path}"
    fm = _parse_frontmatter(skill_path.read_text(encoding="utf-8"))
    assert fm.get("name") == skill_path.parent.name
    assert fm.get("description") and len(fm["description"].strip()) >= 10


def test_skill_cli_commands_and_dry_run_flags_match_real_parser():
    """P1 CLI drift rule: every scenevoice subcommand and --flag referenced in skills exists on the real parser."""
    top_parsers = _subparser_map(_build_parser())
    seen_commands: set[tuple[str, ...]] = set()
    dry_run_commands: set[str] = set()

    for skill_path in ALL_SKILLS:
        text = skill_path.read_text(encoding="utf-8")
        invocations = _extract_cli_invocations(text)
        assert invocations, f"No scenevoice CLI invocations found in {skill_path}"
        for tokens in invocations:
            cmd = tokens[0]
            if cmd in ("-h", "--help"):
                continue
            assert cmd in top_parsers, f"Unknown CLI subcommand {cmd!r} in {skill_path.name}"
            cmd_parser = top_parsers[cmd]
            nested = _subparser_map(cmd_parser)
            rest = tokens[1:]
            if nested and rest and not rest[0].startswith("-"):
                subcmd = rest[0]
                assert subcmd in nested, (
                    f"Unknown nested subcommand '{cmd} {subcmd}' in {skill_path.name}"
                )
                cmd_parser = nested[subcmd]
                seen_commands.add((cmd, subcmd))
                rest = rest[1:]
            else:
                seen_commands.add((cmd,))
            valid_opts = _option_strings(cmd_parser)
            for tok in rest:
                if tok.startswith("-") and tok != "-":
                    opt = tok.split("=", 1)[0]
                    assert opt in valid_opts, (
                        f"Unknown option {opt!r} for command {cmd!r} in {skill_path.name}"
                    )
                    if opt == "--dry-run":
                        dry_run_commands.add(cmd)

    assert ("plan",) in seen_commands
    for required_dry_run in ("synth", "align", "speak"):
        assert required_dry_run in dry_run_commands, (
            f"Missing --dry-run invocation for `scenevoice {required_dry_run}` in skills"
        )
        assert "--dry-run" in _option_strings(top_parsers[required_dry_run])


def test_script_skill_covers_all_portable_markup_tags_and_forbids_unknown_tags():
    """P1 markup drift rule: script skill covers every tag in parse.py and contains no unknown {{...}} tags."""
    text = SCRIPT_SKILL.read_text(encoding="utf-8")
    tags = _TAG_RE.findall(text)
    assert tags, "No {{...}} markup tags found in scenevoice-script/SKILL.md"

    # Every pause preset, vocal cue, delivery span, and escape must be documented.
    assert "{{pause}}" in text
    for preset in PAUSE_PRESETS:
        assert f"{{{{pause:{preset}}}}}" in text, f"Missing pause preset '{{{{pause:{preset}}}}}'"
    for cue in VOCAL_CUES:
        assert f"{{{{{cue}}}}}" in text, f"Missing vocal cue '{{{{{cue}}}}}'"
    for span in DELIVERY_SPANS:
        assert f"{{{{{span}}}}}" in text, f"Missing delivery span '{{{{{span}}}}}'"
        assert f"{{{{/{span}}}}}" in text, f"Missing closing delivery span '{{{{/{span}}}}}'"
    assert r"\{{" in text and r"\}}" in text

    # No unknown {{...}} tag may appear (allow only the meta-placeholder '{{...}}').
    for raw in tags:
        if raw == "...":
            continue
        if raw in DELIVERY_SPANS:
            parsed = parse_markup(f"{{{{{raw}}}}}word{{{{/{raw}}}}}")
        elif raw.startswith("/") and raw[1:] in DELIVERY_SPANS:
            span_name = raw[1:]
            parsed = parse_markup(f"{{{{{span_name}}}}}word{{{{{raw}}}}}")
        else:
            parsed = parse_markup(f"word {{{{{raw}}}}}")
        assert not isinstance(parsed, MarkupError), (
            f"Unknown or invalid markup tag '{{{{{raw}}}}}' in scenevoice-script/SKILL.md: {parsed}"
        )


def test_produce_skill_covers_all_curated_models_and_forbids_unknown_models():
    """P1 model catalog drift rule: produce skill covers every curated MODELS entry and no unknown model IDs."""
    text = PRODUCE_SKILL.read_text(encoding="utf-8")
    for model in MODELS:
        assert model in text, f"Curated model {model!r} missing from scenevoice-produce/SKILL.md"

    # Check every --model VALUE in CLI invocations is valid.
    for tokens in _extract_cli_invocations(text):
        for i, tok in enumerate(tokens):
            if tok == "--model" and i + 1 < len(tokens):
                model_arg = tokens[i + 1]
                if not (model_arg.startswith("<") and model_arg.endswith(">")):
                    assert provider_for_model(model_arg) is not None, (
                        f"Unknown --model {model_arg!r} in scenevoice-produce/SKILL.md"
                    )

    # Check every model-like token in the file is in the curated MODELS catalog.
    for match in _MODEL_LIKE_RE.findall(text):
        assert match in MODELS, (
            f"Unknown or retired model ID {match!r} in scenevoice-produce/SKILL.md"
        )


def test_skills_include_canonical_github_doc_links():
    """P1 doc-link contract: public skills link to canonical GitHub docs rather than local paths."""
    script_text = SCRIPT_SKILL.read_text(encoding="utf-8")
    produce_text = PRODUCE_SKILL.read_text(encoding="utf-8")
    assert SCRIPT_FORMAT_URL in script_text
    assert CLI_DOC_URL in produce_text
    assert SCRIPT_FORMAT_URL in produce_text


def test_produce_skill_states_paid_call_confirmation_and_key_hygiene():
    """P0 security criteria (paid call without confirm; key leak): produce skill requires --dry-run
    preflight + explicit user confirmation before hosted calls and forbids printing or CLI-passing keys."""
    produce_text = PRODUCE_SKILL.read_text(encoding="utf-8")
    lower = produce_text.lower()

    # Paid call without confirm: --dry-run preflight + hosted/hosted_requests check + user confirmation.
    assert "--dry-run" in produce_text
    assert "hosted" in lower and "hosted_requests" in produce_text
    assert "confirm" in lower

    # Key leak: never print keys or pass secrets on the command line.
    assert "keys status" in produce_text
    assert "never" in lower and ("api key" in lower or "secret" in lower)

    # No private local paths leaked into either public skill.
    for skill_path in ALL_SKILLS:
        assert "/Users/" not in skill_path.read_text(encoding="utf-8")
