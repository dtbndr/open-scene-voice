from scenevoice.synth.provider_registry import ELEVENLABS, ProviderSpec
from scenevoice.validation import Violation

_RULE = "synth-option"


def check_unsupported_options(
    spec: ProviderSpec, instruction: str | None
) -> Violation | None:
    """Reject any present instruction the provider ignores (blank or not)."""
    if instruction is not None and not spec.accepts_instruction:
        return Violation(_RULE, f"--instruction is not supported with {spec.unsupported_label}")
    return None


def check_elevenlabs_options(instruction: str | None) -> Violation | None:
    """Reject any present instruction (blank or not). Never raises."""
    return check_unsupported_options(ELEVENLABS, instruction)
