"""Offline end-to-end CLI pipeline for marked-up scripts: plan -> synth -> align -> pack."""

import base64
import csv
import io
import json

from paths_helper import FIXTURES

from scenevoice.cli.main import main
from scenevoice.synth import ELEVENLABS_ENV_NAMES, make_elevenlabs_provider

_V4_FIXTURE = FIXTURES / "elevenlabs" / "markup_v4_observed_2026-12-23.json"
_VOICE = "EXAVITQu4vr4xnSDxMaL"
_KEY = "dummy-eleven-key"
_V4_PCM_BYTES = 249_600  # 5.2s @ 24 kHz mono 16-bit PCM (>= 5.12s fixture alignment end)


def _padded_v4_response() -> bytes:
    fixture = json.loads(_V4_FIXTURE.read_text(encoding="utf-8"))
    response = dict(fixture["response"])
    response["audio_base64"] = base64.b64encode(b"\x00" * _V4_PCM_BYTES).decode("ascii")
    return json.dumps(response).encode("utf-8")


def test_p0_marked_up_pipeline_plan_synth_align_pack_end_to_end(tmp_path, monkeypatch, capsys):
    # P0: full offline CLI pipeline preserves raw markup in plan.json and literal scene.title,
    # reuses free synth_record.json timings in align without OPENROUTER_API_KEY or transcriber calls,
    # and emits clean stripped spoken text across line_timings.json, scene_manifest.csv, and resolve_timeline.otio.
    monkeypatch.chdir(tmp_path)
    for name in ELEVENLABS_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("ELEVENLABS_API_KEY", _KEY)

    raw_body = "{{sigh}} Hello. {{pause:800ms}} {{whisper}}Watch closely.{{/whisper}} Done."
    raw_title = "Opening {{literal}}"
    script_path = tmp_path / "script.md"
    script_path.write_text(f"## {raw_title}\n{raw_body}", encoding="utf-8", newline="\n")
    plan_path = tmp_path / "plan.json"
    out_dir = tmp_path / "pack"

    # 1. plan
    code = main(["plan", str(script_path)])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    plan_path.write_text(captured.out, encoding="utf-8", newline="\n")
    plan_data = json.loads(plan_path.read_text(encoding="utf-8"))
    assert plan_data["scenes"] == [{"ordinal": 1, "title": raw_title, "body": raw_body}]

    # 2. synth (eleven_v4 with recorded 2026-12-23 fixture padded in memory)
    payload = _padded_v4_response()
    post_calls = []

    def fake_post(url, headers, body, timeout):
        post_calls.append(json.loads(body.decode("utf-8")))
        return payload

    def provider_factory(env, model):
        return make_elevenlabs_provider(env, model, post=fake_post)

    code = main(
        ["synth", str(plan_path), "--out", str(out_dir), "--voice", _VOICE, "--model", "eleven_v4"],
        provider_factory=provider_factory,
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert len(post_calls) == 1
    assert post_calls[0]["text"] == "[sighs] Hello. [long pause] [whispers] Watch closely. [normal] Done."

    # 3. align (reuses synth_record.json at zero cost: no OPENROUTER_API_KEY, zero transcriber calls)
    transcriber_built = []

    def fail_transcriber(key):
        transcriber_built.append(key)
        raise AssertionError("transcriber must not be called when synth_record.json timings are reused")

    code = main(["align", str(plan_path), str(out_dir)], transcriber_factory=fail_transcriber)
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert transcriber_built == []
    assert "0 transcribed" in captured.err

    timings_data = json.loads((out_dir / "line_timings.json").read_text(encoding="utf-8"))
    scene_lines = timings_data["scenes"][0]["lines"]
    assert [line["text"] for line in scene_lines] == ["Hello.", "Watch closely.", "Done."]
    assert all(line["start_ms"] is not None for line in scene_lines)

    # 4. pack --editor resolve
    code = main(["pack", "--editor", "resolve", str(plan_path), str(out_dir)])
    captured = capsys.readouterr()
    assert code == 0, captured.err

    # Assert plan.json still raw
    assert json.loads(plan_path.read_text(encoding="utf-8"))["scenes"][0]["body"] == raw_body

    # Assert scene_manifest.csv clean spoken text + literal title
    manifest_rows = list(csv.DictReader(io.StringIO((out_dir / "scene_manifest.csv").read_text(encoding="utf-8"))))
    assert manifest_rows[0]["marker"] == "scene"
    assert manifest_rows[0]["label"] == raw_title
    assert manifest_rows[0]["text"] == "Hello. Watch closely. Done."
    assert [r["text"] for r in manifest_rows[1:]] == ["Hello.", "Watch closely.", "Done."]

    # Assert resolve_timeline.otio clean spoken text + literal title
    otio = json.loads((out_dir / "resolve_timeline.otio").read_text(encoding="utf-8"))
    markers = otio["tracks"]["markers"]
    assert markers[0]["name"] == f"Scene 1: {raw_title}"
    assert markers[0]["comment"] == "Hello. Watch closely. Done."
    assert [m["comment"] for m in markers[1:]] == ["Hello.", "Watch closely.", "Done."]
