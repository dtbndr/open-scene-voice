from scenevoice.synth.models import MODELS
from scenevoice.synth.provider_registry import provider_for_model
from scenevoice.validation import Violation


def check_model(model: str) -> Violation | None:
    """Accept any supported model name or valid OpenRouter author/slug ID (case-sensitive). Never raises."""
    if provider_for_model(model) is not None:
        return None
    return Violation(
        "synth-option",
        f"model must be one of {', '.join(MODELS)}, or an OpenRouter author/slug model ID",
    )
