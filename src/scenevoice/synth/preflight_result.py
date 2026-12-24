from collections.abc import Mapping
from dataclasses import dataclass, field

from scenevoice.markup import SynthSegment
from scenevoice.synth.plan_scene import PlanScene
from scenevoice.synth.record_entry import RecordEntry


@dataclass(frozen=True)
class PreflightResult:
    scenes: list[PlanScene]
    env: dict[str, str]
    total: int = 0  # the plan's scene count, also in scene mode where `scenes` has one entry
    entries: tuple[RecordEntry, ...] = ()  # scene mode: the parsed synth_record.json entries, else empty
    plan: tuple[PlanScene, ...] = ()  # every plan scene in plan order, in full and scene mode
    scene_segments: Mapping[int, tuple[SynthSegment, ...]] = field(default_factory=dict)
    unsupported_markup: Mapping[int, tuple[str, ...]] = field(default_factory=dict)
