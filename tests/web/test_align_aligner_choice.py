import os
from pathlib import Path

import pytest
from detail_helper import sha
from record_helper import local_http_entry, write_record

from scenevoice.web import (
    JobRequest,
    PlannedScene,
    parse_job_request,
    read_record,
)
from scenevoice.web.audio_scan import AudioScan
from scenevoice.web.job_refusal import CHANGED, job_refusal
from scenevoice.web.job_runs import job_runs
from scenevoice.web.plan_run import PlanRun
from scenevoice.web.project_facts import ProjectFacts
from scenevoice.web.script_revision import script_revision
from scenevoice.web.timings_read import TimingsRead

DATA = b"script bytes"
REV = script_revision(DATA)
BODIES = {1: "Hello there.", 2: "Second scene.", 3: "Third one."}
WAVS = {n: f"wav-{n}".encode() for n in BODIES}
SCENES = tuple(PlannedScene(n, f"T{n}", body) for n, body in BODIES.items())


def refusal(tmp_path, aligner, listen):
    """A Gemini record: OpenRouter would listen to all 3 scenes, the local aligner to none."""
    write_record(tmp_path, *(local_http_entry(n, WAVS[n]) for n in BODIES))
    facts = ProjectFacts("ok", SCENES, AudioScan(tuple(BODIES), {n: sha(WAVS[n]) for n in BODIES}), read_record(tmp_path, None), TimingsRead("none"), "none")
    request = JobRequest("align", confirm={"scenes": listen, "revision": REV}, aligner=aligner)
    return job_refusal(request, PlanRun(b"{}", SCENES, REV), DATA, facts)


@pytest.mark.parametrize(("aligner", "listen"), [("local", 3), ("local-http", 3), ("openrouter", 0)])
def test_a_confirm_built_for_the_other_aligner_is_changed(tmp_path, aligner, listen):
    # rule: paid call without confirm (the echo follows the named aligner)
    response = refusal(tmp_path, aligner, listen)
    assert response is not None and response.status == 409 and CHANGED in response.body.decode()


@pytest.mark.parametrize(("aligner", "listen"), [("local", 0), ("local-http", 0), (None, 3)])
def test_a_confirm_built_for_the_named_aligner_passes(tmp_path, aligner, listen):
    # rule: paid call without confirm (the matching confirm is accepted, the no-aligner echo is unchanged)
    assert refusal(tmp_path, aligner, listen) is None


def test_an_aligner_outside_the_allowed_set_is_a_bad_request():
    # rule: an unknown aligner never reaches argv
    confirm = {"scenes": 0, "revision": REV}
    assert parse_job_request({"kind": "align", "aligner": "local", "confirm": confirm}) == JobRequest("align", confirm=confirm, aligner="local")
    assert parse_job_request({"kind": "align", "aligner": "local-http", "confirm": confirm}) == JobRequest("align", confirm=confirm, aligner="local-http")
    assert parse_job_request({"kind": "align", "aligner": "whisper", "confirm": confirm}) is None


@pytest.mark.parametrize("aligner", ["local", "local-http"])
def test_the_align_job_run_carries_the_chosen_aligner_before_the_plan_and_folder(aligner):
    # rule: the named aligner (and only an allowed one) reaches argv
    request = JobRequest("align", aligner=aligner)
    plan = Path(os.path.abspath("/tmp/p.json"))
    folder = Path(os.path.abspath("/ws/v"))
    (argv,) = job_runs(request, plan, folder, (), None)  # type: ignore[arg-type]
    assert argv == ["align", "--progress", "json", "--aligner", aligner, str(plan), str(folder)]
