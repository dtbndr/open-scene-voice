from scenevoice.markup import summarize_markup

from .plan_problem import PlanProblem
from .plan_run import PlanRun
from .script_bytes import ScriptBytes
from .script_revision import script_revision


def _scene_markup(body: str) -> dict[str, object]:
    try:
        summary = summarize_markup(body)
    except ValueError:
        return {"tags": [], "pause_requests": 1}
    return {"tags": list(summary.tags), "pause_requests": summary.pause_requests}


def describe_script(script: ScriptBytes, plan: PlanRun | PlanProblem | None) -> dict[str, object]:
    """The `script` object of the project detail; `plan` is None only when no plan was run (absent or unreadable)."""
    problem = plan if isinstance(plan, PlanProblem) else script.problem
    scenes = plan.scenes if isinstance(plan, PlanRun) else ()
    return {
        "present": script.data is not None or script.problem is not None,
        "ok": isinstance(plan, PlanRun),
        "revision": script_revision(script.data) if script.data is not None else None,
        "problem": None if problem is None else {"line": problem.line, "message": problem.message},
        "scenes": [
            {"ordinal": s.ordinal, "title": s.title, "characters": len(s.body), "markup": _scene_markup(s.body)}
            for s in scenes
        ],
        "total_characters": sum(len(s.body) for s in scenes),
    }
