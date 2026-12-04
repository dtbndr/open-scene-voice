from scenevoice.synth.provider_registry import ELEVENLABS, ProviderSpec
from scenevoice.validation import Violation

_RULE = "synth-option"


def check_unsupported_options(
    spec: ProviderSpec, language: str | None, instruction: str | None
) -> Violation | None:
    """Reject any present language the provider ignores, then any present instruction (blank or not)."""
    if language is not None and not spec.accepts_language:
        return Violation(_RULE, f"--language is not supported with {spec.unsupported_label}")
    if instruction is not None and not spec.accepts_instruction:
        return Violation(_RULE, f"--instruction is not supported with {spec.unsupported_label}")
    return None


def check_elevenlabs_options(language: str | None, instruction: str | None) -> Violation | None:
    """Reject any present language, then any present instruction (blank or not). Never raises."""
    return check_unsupported_options(ELEVENLABS, language, instruction)
