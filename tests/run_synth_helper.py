"""Shared in-process run_synth driver for the full-run tests (not the --scene tests: see synth_scene_helper)."""

import io
import json
from collections import namedtuple

from common_helper import Stdin
from wav_helper import make_wav

from scenevoice.synth import Alignment, ProviderAudio, run_synth

KEY = "SeCrEt-key-0123456789"
ENV = {
    "ELEVENLABS_API_KEY": KEY,
}
AUDIO = ProviderAudio("audio/wav", make_wav())
ELEVEN_AUDIO = ProviderAudio("audio/wav", make_wav(), Alignment(("a",), (0.0,), (0.1,)))
PREFIX = "scenevoice synth: "
Call = namedtuple("Call", "body voice style env_count")


def plan_json(n=3, title="a title"):
    scenes = [{"ordinal": i, "title": title, "body": f"body {i}"} for i in range(1, n + 1)]
    return json.dumps({"scenes": scenes})


class Recorder:
    def __init__(self, provider=None, factory_error=None):
        self.envs = []
        self.models = []
        self.directories = []
        self.calls = []
        self.provider_impl = provider
        self.factory_error = factory_error

    def factory(self, env, model, *, directory=None):  # keyless providers are given the project folder
        self.envs.append(env)
        self.models.append(model)
        self.directories.append(directory)
        if self.factory_error is not None:
            raise self.factory_error

        def provider(request):
            self.calls.append(
                Call(request.body, request.voice, request.instruction, len(self.envs))
            )
            if self.provider_impl is not None:
                return self.provider_impl(len(self.calls))
            return ELEVEN_AUDIO if model.startswith("eleven") else AUDIO

        return provider


def run(tmp_path, rec, plan=None, stdin=None, stderr=None, env=ENV, **kw):
    stderr = stderr if stderr is not None else io.StringIO()
    if plan is None and stdin is None:
        plan = tmp_path / "plan.json"
        plan.write_text(plan_json())
    args = dict(
        plan_path=plan,
        stdin=stdin if stdin is not None else Stdin("", tty=True),
        process_env=env,
        dotenv_path=tmp_path / "missing.env",
        out_dir=tmp_path / "out",
        voice="voice-id",
        model="eleven_flash_v2_5",
        instruction=None,
        provider_factory=rec.factory,
        stderr=stderr,
    )
    args.update(kw)
    code = run_synth(**args)
    return code, stderr.getvalue() if isinstance(stderr, io.StringIO) else ""


def wavs(tmp_path):
    return sorted(p.name for p in (tmp_path / "out" / "audio").iterdir())
