import io
import json
from collections import namedtuple

from wav_helper import make_wav

from scenevoice.synth import Alignment, ProviderAudio, run_synth

ENV = {
    "ELEVENLABS_API_KEY": "SeCrEt-key-0123456789",
}
PREFIX = "scenevoice synth: "
OLD = b"OLD-BYTES-DISTINGUISHABLE"
NEW_AUDIO = ProviderAudio("audio/wav", make_wav(frames=20), Alignment(("a",), (0.0,), (0.1,)))
Call = namedtuple("Call", "body voice style")


class Rec:
    def __init__(self, impl=None):
        self.factory_calls = 0
        self.calls = []
        self.impl = impl

    def factory(self, env, model):
        self.factory_calls += 1

        def provider(request):
            body = request.body
            voice = request.voice
            style = request.instruction
            self.calls.append(Call(body, voice, style))
            if self.impl is not None:
                return self.impl()
            return NEW_AUDIO

        return provider


def make_plan(tmp_path, n=3, bodies=None):
    scenes = [
        {"ordinal": i, "title": "t", "body": (bodies or {}).get(i, f"body {i}")}
        for i in range(1, n + 1)
    ]
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"scenes": scenes}))
    return path


def make_out(tmp_path, names=("001.wav", "002.wav", "003.wav")):
    out = tmp_path / "out"
    (out / "audio").mkdir(parents=True)
    for name in names:
        (out / "audio" / name).write_bytes(OLD + name.encode())
    return out


def run(tmp_path, rec, scene=2, plan=None, env=ENV, **kw):
    stderr = io.StringIO()
    args = dict(
        plan_path=plan if plan is not None else make_plan(tmp_path),
        stdin=None,
        process_env=env,
        dotenv_path=tmp_path / "missing.env",
        out_dir=tmp_path / "out",
        voice="voice-id",
        model="eleven_flash_v2_5",
        instruction=None,
        provider_factory=rec.factory,
        stderr=stderr,
        scene=scene,
    )
    args.update(kw)
    code = run_synth(**args)
    return code, stderr.getvalue()


def snapshot(out):
    return {p.name: p.read_bytes() for p in (out / "audio").iterdir()}


def no_temp(out):
    return [p.name for p in (out / "audio").iterdir() if p.name.startswith(".write-")] == []

