from collections.abc import Sequence

from scenevoice.synth.limits import CHAR_LIMITS
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.validation import Violation

_RULE = "synth-limit"


def check_body_chars(
    scenes: Sequence[PlanScene], model: str, *, default_limit: int | None = None
) -> Violation | None:
    """Every scene body alone against the model's code-point limit.

    Assumes encodable text (the plan check runs first); ignores the scene count.
    Raises KeyError(model) when `model` is not in CHAR_LIMITS and `default_limit` is None.
    """
    if model in CHAR_LIMITS:
        limit = CHAR_LIMITS[model]
    elif default_limit is not None:
        limit = default_limit
    else:
        raise KeyError(model)
    offenders = []
    for scene in scenes:
        size = len(scene.body)
        if size > limit:
            offenders.append(f"scene {scene.ordinal}: {size} characters")
    if offenders:
        return Violation(_RULE, f"body over {limit} characters: " + "; ".join(offenders))
    return None
