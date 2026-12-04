"""Web server side of Qwen (WS60 slice F): the catalog entry, its presence `installed`, and a failure reaching the web job."""

import io
import json
from pathlib import Path

from run_synth_helper import Recorder, run
from tools_helper import fake_tool

from scenevoice.tools.qwen import QWEN_COMMAND
from scenevoice.tools.settings import QWEN_MODEL
from scenevoice.web import failure_from_events, parse_event_line
from scenevoice.web.request import Request
from scenevoice.web.run_runs import RUN_FAILURE

MODEL = "qwen3-tts-customvoice"
VOICES = ["serena", "vivian", "uncle_fu", "ryan", "aiden", "ono_anna", "sohee", "eric", "dylan"]


def _ready_env(tmp_path: Path) -> dict[str, str]:
    user_bin = tmp_path / "user-bin"
    user_bin.mkdir(exist_ok=True)
    fake_tool(user_bin, QWEN_COMMAND, "raise SystemExit(0)")
    model_dir = tmp_path / "qwen-model"
    model_dir.mkdir(exist_ok=True)
    return {"PATH": str(user_bin), QWEN_MODEL: str(model_dir)}


def catalog_qwen(environ: dict[str, str]):
    from scenevoice.web.get_catalog import get_catalog

    response = get_catalog(environ)["/api/catalog"]["GET"](Request("GET", "/api/catalog"))
    return json.loads(response.body)["providers"]["qwen"]


def test_the_catalog_lists_qwen_with_its_nine_voices_and_installed_presence_p1(tmp_path: Path):
    # P1: catalog lists Qwen with its 9 voices and presence-based `installed`.
    env = _ready_env(tmp_path)
    spec = catalog_qwen(env)
    assert spec["id"] == "qwen" and spec["models"] == [MODEL] and spec["voices"] == VOICES
    assert spec["env_names"] == [] and (spec["accepts_language"], spec["accepts_instruction"]) == (False, False)
    assert spec["installed"] == {MODEL: True}

    assert catalog_qwen({"PATH": str(tmp_path / "empty")})["installed"] == {MODEL: False}


def test_a_qwen_not_ready_failure_reaches_the_web_job_as_a_plain_sentence_p1(tmp_path: Path):
    # P1 wiring: preflight returns the sentence before any file is written, and the child's fail event carries it as invalid_input.
    stderr = io.StringIO()
    code, _ = run(
        tmp_path, Recorder(), env={"PATH": str(tmp_path / "empty")}, model=MODEL, voice="ryan",
        language=None, stderr=stderr, progress_mode="json",
    )  # fmt: skip
    assert code != 0
    events = [e for e in (parse_event_line(line) for line in stderr.getvalue().splitlines()) if e is not None]
    info = failure_from_events(events, outcome="failed", message=RUN_FAILURE)
    assert info is not None and info["kind"] == "invalid_input"
    assert QWEN_COMMAND in info["message"]
