---
name: scenevoice-produce
description: "Produce voiceover packs and clips with the SceneVoice CLI using live inspection, mandatory --dry-run preflight, and hosted-call confirmation."
---

# SceneVoice Production Workflow

Use this workflow to inspect the local environment, preflight synthesis/alignment safely, and produce a voiceover pack or single-line clip with the `scenevoice` CLI.

Full references:
- CLI reference: [docs/cli.md](https://github.com/dtbndr/open-scene-voice/blob/main/docs/cli.md)
- Script format: [docs/script-format.md](https://github.com/dtbndr/open-scene-voice/blob/main/docs/script-format.md)

## 1. Inspect the environment first

Before choosing a model or voice, inspect what is installed and configured (check `scenevoice --help` or `scenevoice synth --help` for exact flags):

```bash
scenevoice tools status
scenevoice tools check
scenevoice keys status
scenevoice voices list
```

## 2. Key hygiene

- Never print, echo, or log API keys or secret values, and never pass API keys on the command line.
- Use `scenevoice keys status` to check which keys are saved. If a required key is missing, ask the user to add it via `scenevoice keys set <NAME>` (reads from stdin) or their environment.

## 3. Choose a model and voice (one provider per script)

Pick one provider and model per script pack — do not mix providers across scenes in the same pack.

- **OpenRouter (hosted, `OPENROUTER_API_KEY`):** `google/gemini-3.8-flash-tts`, `google/gemini-3.8-flash-lite-tts`, `fish-audio/s3-pro` (or any valid OpenRouter `author/slug` TTS model ID).
- **Deepgram (hosted, `DEEPGRAM_API_KEY`):** `deepgram-aura-2`, `deepgram-flux`.
- **ElevenLabs (hosted, `ELEVENLABS_API_KEY`):** `eleven_flash_v2_5`, `eleven_v4`.
- **Local starter (offline via `scenevoice-local`, no key):** `local-kokoro`, `local-kitten`, `local-piper`, `local-pocket`, `local-custom`.
- **Local HTTP (loopback server, no key sent):** `local-http`.

Use `custom:<slug>` from `scenevoice voices list` for cloning models (`fish-audio/s3-pro`, `local-pocket`, or dual-mode models).

## 4. Mandatory `--dry-run` preflight and hosted-call confirmation

Always run `--dry-run` before executing `synth`, `align`, or `speak`:

```bash
scenevoice synth plan.json --out pack --model <model> --voice <voice> --dry-run
scenevoice align plan.json pack --dry-run
scenevoice speak "Hello." --out clip.wav --model <model> --voice <voice> --dry-run
```

- `--dry-run` validates read-only offline preflight checks (plan, model/voice, markup, key/tool readiness) and prints a JSON summary without writing files or calling providers. Output directory creation and filesystem writability are checked during real execution, not `--dry-run`.
- Inspect `hosted` and `hosted_requests` in the JSON output. Whenever `hosted` is `true` or `hosted_requests > 0`, stop, report the request count and target model/aligner to the user, and obtain explicit confirmation before running without `--dry-run`.

## 5. Run the 4-stage pipeline (or `speak`)

1. **Plan:**
   ```bash
   scenevoice plan script.md > plan.json
   ```
2. **Synthesize** (after `--dry-run` and any needed confirmation; add `--strict-markup` to reject unsupported cues/spans, or `--instruction` where supported):
   ```bash
   scenevoice synth plan.json --out pack --model <model> --voice <voice>
   ```
   To iterate on individual scenes without re-synthesizing the whole pack, pass `--scene N` (repeatable) with the original `--model`, `--voice`, and `--instruction`:
   ```bash
   scenevoice synth plan.json --out pack --model <model> --voice <voice> --scene 1 --dry-run
   ```
3. **Align** (after `--dry-run` and any needed confirmation; pass `--aligner local`, `--aligner local-http`, or `--aligner openrouter` when overriding the default):
   ```bash
   scenevoice align plan.json pack
   ```
4. **Pack** (offline; writes `scene_manifest.csv` and, with `--editor resolve`, `resolve_timeline.otio`):
   ```bash
   scenevoice pack plan.json pack --editor resolve
   ```

For a single short clip instead of a full pack, preflight and run `scenevoice speak`:

```bash
scenevoice speak "Hello." --out clip.wav --model <model> --voice <voice>
```
