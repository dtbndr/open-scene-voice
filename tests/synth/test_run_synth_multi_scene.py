"""run_synth try/finally + signal teardown, ProviderError propagation, and repeatable --scene N."""

from __future__ import annotations

import io
import json
import signal
import threading

import pytest
from run_synth_helper import AUDIO, ENV, Recorder, plan_json, run

from scenevoice.synth import ProviderError, run_synth
from scenevoice.synth.final_ok_text import final_ok_text
from scenevoice.synth.plan_scene import PlanScene


class _CloseableProvider:
    def __init__(self, on_call):
        self._on_call = on_call
        self.calls: list[str] = []
        self.closed = 0

    def __call__(self, request):
        self.calls.append(request.body)
        return self._on_call(len(self.calls), request)

    def close(self) -> None:
        self.closed += 1


def _seed_pack(tmp_path, *, scenes: int = 3):
    rec = Recorder()
    plan = tmp_path / "plan.json"
    plan.write_text(plan_json(scenes), encoding="utf-8")
    code, err = run(tmp_path, rec, plan=plan)
    assert code == 0, err
    return plan


@pytest.mark.parametrize(
    ("error", "expected_kind", "expected_status"),
    [
        pytest.param(
            ProviderError("wrapper timed out", kind="provider_down"),
            "provider_down",
            None,
            id="explicit-provider-down",
        ),
        pytest.param(
            ProviderError("HTTP 503", status=503, kind=None),
            "provider_down",
            503,
            id="status-503-maps-to-provider-down",
        ),
    ],
)
def test_p0_run_synth_propagates_provider_factory_error_kind_and_status(tmp_path, error, expected_kind, expected_status):
    # P0: provider_factory ProviderError preserves kind (via failure_kind fallback) and status in JSON progress mode.
    rec = Recorder(factory_error=error)
    code, err = run(tmp_path, rec, progress_mode="json")
    assert code == 1
    events = [json.loads(line) for line in err.splitlines()]
    failed = [e for e in events if e.get("event") == "fail"]
    assert len(failed) == 1
    assert failed[0]["kind"] == expected_kind
    assert failed[0].get("status") == expected_status


def test_p0_run_synth_calls_provider_close_on_success_and_mid_run_error(tmp_path):
    # P0: run_synth try/finally always calls provider.close() after success and after a mid-run scene failure.
    providers: list[_CloseableProvider] = []

    def ok_factory(env, model):
        p = _CloseableProvider(lambda n, _req: AUDIO)
        providers.append(p)
        return p

    err_ok = io.StringIO()
    plan = tmp_path / "plan.json"
    plan.write_text(plan_json(2), encoding="utf-8")
    code_ok = run_synth(
        plan, None, ENV, tmp_path / "missing.env", tmp_path / "out-ok",
        "Callirrhoe", "gemini-3.8-flash-tts", "en-GB", None, ok_factory, err_ok,
    )
    assert code_ok == 0, err_ok.getvalue()
    assert len(providers) == 1 and providers[0].closed == 1

    def failing_factory(env, model):
        def on_call(n, _req):
            if n == 2:
                raise ProviderError("boom", kind="provider_down")
            return AUDIO

        p = _CloseableProvider(on_call)
        providers.append(p)
        return p

    err_fail = io.StringIO()
    code_fail = run_synth(
        plan, None, ENV, tmp_path / "missing.env", tmp_path / "out-fail",
        "Callirrhoe", "gemini-3.8-flash-tts", "en-GB", None, failing_factory, err_fail,
    )
    assert code_fail == 1
    assert len(providers) == 2 and providers[1].closed == 1


@pytest.mark.parametrize(
    "trigger",
    [
        pytest.param("keyboard-interrupt", id="keyboard-interrupt"),
        pytest.param("sigterm", id="sigterm"),
    ],
)
def test_p0_run_synth_closes_provider_on_interrupt_and_restores_signals(tmp_path, trigger):
    # P0: KeyboardInterrupt / SIGTERM in run_synth closes provider, emits FAIL interrupted, returns 1, restores handlers.
    before_int = signal.getsignal(signal.SIGINT)
    before_term = signal.getsignal(signal.SIGTERM)
    created: list[_CloseableProvider] = []

    def factory(env, model):
        def on_call(n, _req):
            if trigger == "keyboard-interrupt":
                raise KeyboardInterrupt
            signal.raise_signal(signal.SIGTERM)
            return AUDIO

        p = _CloseableProvider(on_call)
        created.append(p)
        return p

    plan = tmp_path / "plan.json"
    plan.write_text(plan_json(2), encoding="utf-8")
    err = io.StringIO()
    code = run_synth(
        plan, None, ENV, tmp_path / "missing.env", tmp_path / "out",
        "Callirrhoe", "gemini-3.8-flash-tts", "en-GB", None, factory, err,
    )
    assert code == 1
    assert "FAIL interrupted" in err.getvalue()
    assert len(created) == 1 and created[0].closed == 1
    assert signal.getsignal(signal.SIGINT) == before_int
    assert signal.getsignal(signal.SIGTERM) == before_term


def test_p1_run_synth_in_background_thread_skips_signal_install_and_still_closes(tmp_path):
    # P1: run_synth in a non-main thread must not raise ValueError on signal.signal and still calls provider.close().
    created: list[_CloseableProvider] = []
    outcome: dict[str, object] = {}

    def factory(env, model):
        p = _CloseableProvider(lambda n, _req: AUDIO)
        created.append(p)
        return p

    plan = tmp_path / "plan.json"
    plan.write_text(plan_json(1), encoding="utf-8")

    def worker():
        try:
            err = io.StringIO()
            code = run_synth(
                plan, None, ENV, tmp_path / "missing.env", tmp_path / "out",
                "Callirrhoe", "gemini-3.8-flash-tts", "en-GB", None, factory, err,
            )
            outcome["code"] = code
            outcome["err"] = err.getvalue()
        except BaseException as exc:
            outcome["exc"] = exc

    t = threading.Thread(target=worker)
    t.start()
    t.join(5.0)
    assert "exc" not in outcome, outcome.get("exc")
    assert outcome["code"] == 0
    assert len(created) == 1 and created[0].closed == 1


@pytest.mark.parametrize(
    "bad_scene",
    [
        pytest.param(True, id="bare-bool"),
        pytest.param([True], id="list-with-bool"),
        pytest.param([], id="empty-list"),
        pytest.param((), id="empty-tuple"),
        pytest.param([2, 2], id="duplicate-ordinals"),
    ],
)
def test_p0_run_synth_rejects_invalid_scene_sequences_before_provider(tmp_path, bad_scene):
    # P0: bool, empty sequences, and duplicate ordinals are refused as invalid_input without calling provider.
    plan = _seed_pack(tmp_path, scenes=3)
    rec = Recorder()
    code, err = run(tmp_path, rec, plan=plan, scene=bad_scene)
    assert code == 1
    assert "FAIL" in err
    assert rec.models == []


def test_p1_single_scene_int_and_single_element_sequence_keep_ok_scene_line(tmp_path):
    # P1: single --scene N (int or [N]) prints `OK scene N written to DIR/audio/NNN.wav`.
    plan = _seed_pack(tmp_path, scenes=3)
    out = tmp_path / "out"
    for arg in (2, [2]):
        rec = Recorder()
        code, err = run(tmp_path, rec, plan=plan, scene=arg)
        assert code == 0, err
        assert err.splitlines()[-1] == f"scenevoice synth: OK scene 2 written to {out / 'audio' / '002.wav'}"
        assert [c.body for c in rec.calls] == ["body 2"]

    scenes = [PlanScene(2, "t", "body 2")]
    assert final_ok_text(scenes, [2], out) == f"OK scene 2 written to {out / 'audio' / '002.wav'}"
    assert final_ok_text([PlanScene(1, "t", "a"), PlanScene(3, "t", "c")], [3, 1], out) == f"OK 2 scenes written to {out}"


def test_p0_multi_scene_sorts_canonically_voices_once_and_updates_record(tmp_path):
    # P0: --scene 3 --scene 1 sorts to [1, 3], validates/notes deterministically, uses one provider, updates record, prints OK 2 scenes.
    plan = _seed_pack(tmp_path, scenes=3)
    out = tmp_path / "out"
    record_path = out / "synth_record.json"
    # Keep scene 1 in record and remove scene 3 so scene 3 exercises missing_entry_note while scene 1 checks settings.
    doc = json.loads(record_path.read_text(encoding="utf-8"))
    doc["scenes"] = [e for e in doc["scenes"] if e["ordinal"] != 3]
    record_path.write_text(json.dumps(doc), encoding="utf-8")

    created: list[_CloseableProvider] = []

    def factory(env, model):
        p = _CloseableProvider(lambda n, _req: AUDIO)
        created.append(p)
        return p

    err = io.StringIO()
    code = run_synth(
        plan, None, ENV, tmp_path / "missing.env", out,
        "Callirrhoe", "gemini-3.8-flash-tts", "en-GB", None, factory, err,
        scene=[3, 1],
    )
    output = err.getvalue()
    assert code == 0, output
    assert len(created) == 1 and created[0].closed == 1
    assert created[0].calls == ["body 1", "body 3"]
    assert "NOTE" in output and "scene 3" in output
    assert output.splitlines()[-1] == f"scenevoice synth: OK 2 scenes written to {out}"
    updated = json.loads(record_path.read_text(encoding="utf-8"))
    assert [e["ordinal"] for e in updated["scenes"]] == [1, 2, 3]


def test_p1_multi_scene_missing_record_emits_note_for_first_sorted_ordinal(tmp_path):
    # P1: when synth_record.json is absent, --scene 3 --scene 1 emits missing_record_note for sorted first ordinal (1).
    plan = _seed_pack(tmp_path, scenes=3)
    (tmp_path / "out" / "synth_record.json").unlink()
    rec = Recorder()
    code, err = run(tmp_path, rec, plan=plan, scene=[3, 1])
    assert code == 0, err
    assert "NOTE" in err and "scene 1" in err
    assert [c.body for c in rec.calls] == ["body 1", "body 3"]


def test_p1_run_synth_latches_signals_during_close_so_late_sigterm_completes_teardown(tmp_path):
    # P1: a SIGTERM arriving inside provider.close() after normal completion must not abort teardown, escape, or leak handlers.
    before_int = signal.getsignal(signal.SIGINT)
    before_term = signal.getsignal(signal.SIGTERM)
    close_finished = False

    class _LateSignalProvider:
        def __call__(self, request):
            return AUDIO

        def close(self) -> None:
            nonlocal close_finished
            signal.raise_signal(signal.SIGTERM)
            close_finished = True

    plan = tmp_path / "plan.json"
    plan.write_text(plan_json(1), encoding="utf-8")
    err = io.StringIO()
    code = run_synth(
        plan, None, ENV, tmp_path / "missing.env", tmp_path / "out",
        "Callirrhoe", "gemini-3.8-flash-tts", "en-GB", None,
        lambda env, model: _LateSignalProvider(), err,
    )
    assert code == 0, err.getvalue()
    assert close_finished is True
    assert signal.getsignal(signal.SIGINT) == before_int
    assert signal.getsignal(signal.SIGTERM) == before_term


def test_p1_run_synth_restores_signal_handlers_even_when_provider_close_raises(tmp_path):
    # P1: an exception raised inside provider.close() must still restore prior SIGINT/SIGTERM handlers.
    before_int = signal.getsignal(signal.SIGINT)
    before_term = signal.getsignal(signal.SIGTERM)

    class _BoomCloseProvider:
        def __call__(self, request):
            return AUDIO

        def close(self) -> None:
            raise RuntimeError("close exploded")

    plan = tmp_path / "plan.json"
    plan.write_text(plan_json(1), encoding="utf-8")
    err = io.StringIO()
    with pytest.raises(RuntimeError, match="close exploded"):
        run_synth(
            plan, None, ENV, tmp_path / "missing.env", tmp_path / "out",
            "Callirrhoe", "gemini-3.8-flash-tts", "en-GB", None,
            lambda env, model: _BoomCloseProvider(), err,
        )
    assert signal.getsignal(signal.SIGINT) == before_int
    assert signal.getsignal(signal.SIGTERM) == before_term
