"""Kokoro registry spec, body limit, record parsing, readiness check, and dynamic voice listing."""

import importlib
import json
import sys

import pytest

from scenevoice.synth import MODELS, parse_record
from scenevoice.synth.check_body_chars import check_body_chars
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.provider_registry import provider_for_model
from scenevoice.tools.kokoro import Kokoro

MODEL = "kokoro"
SHA = "a" * 64


def test_kokoro_model_resolves_to_a_keyless_local_spec():
    # P1: Kokoro is chosen by --model alone and needs no key, language or instruction.
    assert MODEL in MODELS
    assert "kokoro-v1.0-int8" not in MODELS and "kokoro-v1.0-fp32" not in MODELS
    spec = provider_for_model(MODEL)
    assert spec is not None
    assert spec.voices == ()
    assert spec.list_voices is not None
    assert spec.env_names == () and spec.secret_env_name == ""
    assert spec.local_alignment and not spec.accepts_language and not spec.accepts_instruction
    assert spec.voice_error and spec.unsupported_label


@pytest.mark.parametrize(("size", "over"), [(5000, False), (5001, True)])
def test_kokoro_body_limit_boundary(size, over):
    # P1: per-scene body cap of 5000 characters: at the cap passes, one over names the scene.
    violation = check_body_chars([PlanScene(1, "t", "x" * size)], MODEL)
    if over:
        assert violation is not None
        assert violation.message == "body over 5000 characters: scene 1: 5001 characters"
    else:
        assert violation is None


def _record(**overrides):
    entry = {"ordinal": 1, "sha256": SHA, "voice": "af_heart", "model": MODEL,
             "language": None, "instruction": None, "alignment": None}  # fmt: skip
    entry.update(overrides)
    return json.dumps({"scenes": [entry]}).encode()


@pytest.mark.parametrize(
    "overrides",
    [
        {"language": "en-GB"},  # a Kokoro record never carries a language
        {"instruction": "calm"},  # nor an instruction
        {"alignment": {"characters": []}},  # nor a hosted alignment
    ],
)
def test_kokoro_record_with_provider_fields_is_malformed(overrides):
    # P1: a record entry's null fields are part of its shape; anything else is refused, never repaired.
    assert not isinstance(parse_record(_record(**overrides)), tuple)


def test_kokoro_record_entry_with_null_fields_parses():
    # P1: the Kokoro entry shape: language, instruction and alignment all null.
    entries = parse_record(_record())
    assert isinstance(entries, tuple)
    entry = entries[0]
    assert (entry.model, entry.language, entry.instruction, entry.alignment) == (MODEL, None, None, None)


def test_readiness_delegates_to_find_kokoro(monkeypatch):
    # P1: a user without kokoro, en_core_web_sm, or cached model/voices gets one plain sentence before any file is written.
    importlib.import_module("scenevoice.synth.kokoro_ready")
    module = sys.modules["scenevoice.synth.kokoro_ready"]
    monkeypatch.setattr(module, "find_kokoro", lambda env: "missing kokoro")
    assert module.kokoro_not_ready({}, MODEL) == "missing kokoro"

    monkeypatch.setattr(module, "find_kokoro", lambda env: Kokoro("/bin/kokoro", "/bin/py", ("af_heart",)))
    assert module.kokoro_not_ready({}, MODEL) is None
