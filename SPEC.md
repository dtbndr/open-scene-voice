# SceneVoice product boundary

The `audio/` folder layout and the optional Resolve timeline below were reopened on 2026-10-07. The `audio/` folder layout (WS22) and the `pack --editor resolve` timeline with scene markers (WS23) are implemented; the line markers, check 4a and the `NOTE` lines are implemented in WS25, and `scenevoice align` is built in WS25 (offline) and was live-accepted in WS26 (2026-10-09, with a real key and in DaVinci Resolve 21.1.1); its record path (check 5a, start times from `DIR/synth_record.json` for ElevenLabs scenes) is built in WS32 and was accepted offline on the R2 pack. Since WS57, `scene_manifest.csv` also carries the scene and line markers, one row per marker, so an editor without a supported timeline can place them by hand. `synth`, `align` and `pack` are described in `docs/cli.md` and pinned by their tests.

## Product direction

SceneVoice is open source for self-use by video creators and editors, alongside the done-for-you Voice Your Scenes service.

Release 2 is in scope: a local web client over the CLI, so creators who do not work in a terminal can run the same plan, synth, align and pack work in a browser. Everything runs on the user's machine, and the CLI keeps its existing capabilities unchanged and remains the contract the web client works through. Users bring their own provider keys, stored per user on their machine and never shown back in the browser. New capabilities arrive as CLI commands first. A creator can plan the pictures: `scenevoice beats` asks a hosted language model, through OpenRouter, to describe each scene's visual beats from the saved script, written as a separate sidecar file that is not part of the script, the pack or the timeline. The script text leaves the machine for OpenRouter, and the call uses provider quota. The web client offers it only for a saved script that passes the check.

## Output

A scene-marked creator script becomes a pack folder (`DIR`) holding:

- `resolve_timeline.otio`, a DaVinci Resolve timeline with the scene audio linked, the pauses between clips and scene and line markers already placed, so an editor imports it in one step (written by `pack --editor resolve`);
- ordered per-scene WAVs in an `audio/` folder, which the timeline links to;
- `scene_manifest.csv`, the clips and the same scene and line markers, for editors the timeline does not cover.

The timeline is the product; the WAVs and the manifest are what it is built from and the fallback for other editors. Without `--editor resolve` the pack is the WAVs plus the manifest. The line markers rest on line timings that `scenevoice align [PLAN] DIR` writes to `DIR` beforehand (it has no language option; `--aligner local` is an opt-in offline alternative that runs the user's own `whisper-cli` and model with no key and no network for scenes that would otherwise go to transcription; see `docs/cli.md`); `pack` itself never calls `align`. Every `pack` run reads `DIR/line_timings.json`: a scene gets line markers only when its timings match its current audio. Without the file, or with one it cannot use, plain `pack` notes it and writes scene markers only; `--editor resolve` does the same: it notes it and writes scene markers only.

### `scene_manifest.csv`

One header row, then one row per marker. For each scene in script order comes its scene row, then a row for each of its line markers in time order. Every scene has a scene row; line rows appear only for scenes whose line timings match the current audio, and a line with no marker gets no row. The rows are the same markers the Resolve timeline holds. It gives an editor without a supported timeline (Final Cut Pro, Premiere Pro, and similar) what they need to place the clips and the markers by hand.

Times are in seconds with 3 decimal places and `.` as the decimal point. `timeline_s` assumes the pack layout, the same one `resolve_timeline.otio` uses: the clips back to back in script order from 0, each cut to whole 1/24 s frames, with a 10-frame gap between clips. `offset_s` does not depend on the layout, so it holds wherever the clip is placed.

| Column | Scene row | Line row |
| --- | --- | --- |
| `scene` | 1-based scene number, in script order | the scene the line belongs to |
| `marker` | `scene` | `line` |
| `line` | empty | 1-based line number within the scene |
| `label` | scene label as written in the creator script | empty |
| `file` | WAV path, `audio/NNN.wav`, relative to the pack folder | the scene's WAV path |
| `duration_s` | WAV length, before the cut to whole frames | empty |
| `offset_s` | `0.000` | the line marker's place inside the clip |
| `timeline_s` | clip start on the pack layout | the line marker's place on the pack layout |
| `text` | the scene's text as written | the line's text |

A line row gives where the marker is placed, not the raw line start: the start rounded to the nearest 1/24 s frame, kept inside the clip, and moved to the next free frame when two markers would share one. A clip shorter than one frame has no place on the timeline: its scene row leaves `offset_s` and `timeline_s` empty.

## Provider

The TTS provider is inferred from the required `--model` choice on `synth` (`synth --voice`, `synth --model`); there is no `--provider` flag and no default model (see `docs/cli.md` and its tests). Each script, hence each pack, is voiced by one provider, chosen for the script, and `synth --scene N` uses the same provider; mixed-provider packs are unsupported.

**Hosted TTS (BYOK):**

- **Vertex AI** — `gemini-3.8-flash-tts` (superseded `gemini-3.1-flash-tts-preview` in M4) and `gemini-3.8-flash-lite-tts`, with the 30 prebuilt Gemini TTS voices.
- **ElevenLabs** — `eleven_flash_v2_5` and `eleven_v4`, with a BYOK key.

**Local TTS (BYOLI — SceneVoice installs and downloads nothing):**

- **Piper** (`--model piper`) — runs on the user's machine with no key and no hosted call, using the user's `piper` command and `SCENEVOICE_PIPER_VOICES_DIR`.
- **Hugging Face TTS** (`--model hf-tts`) — launches the user's installed `scenevoice-hf-tts` companion wrapper on demand over loopback against an already-cached local model named by `SCENEVOICE_HF_TTS_MODEL` (pre-built voice(s) only, strictly offline, keyless, no hosted call, and torn down when `synth` exits).
- **Local HTTP** (`--model local-http`) — posts `POST /v1/audio/speech` (returning WAV) to an operator-configured loopback URL (`SCENEVOICE_LOCAL_HTTP_URL`, optional `SCENEVOICE_LOCAL_HTTP_MODEL`). SceneVoice sends no saved API keys, makes no direct hosted TTS call, and posts script text only to that loopback URL; the operator verifies where the configured server computes and whether it incurs charges (`tools check` proves reachability only).

**Alignment and beats:**

- **Local providers (`piper`, `hf-tts`, `local-http`)** time line markers locally by default using the user's `whisper-cli` and `SCENEVOICE_WHISPER_MODEL`, unless `--aligner openrouter` is given.
- **OpenRouter** is used by `align` and `beats` only:
  - `align` uses `openai/whisper-large-v3-turbo` for scenes without record start times, unless `--aligner local` is given (which aligns locally with no OpenRouter call; see `docs/cli.md`). If an ElevenLabs scene's recorded text differs from the plan and no `--aligner` is given, the run stops without reading a key or sending audio until the user runs `synth --scene N` again or passes `--aligner local` or `--aligner openrouter`.
  - `beats` uses a chat model chosen by `--model`.

## Out of scope

- Inherited normalization, limiting, de-essing, defect flags, reports, and self-checks
- Master WAV, marker files in other editors' own formats, EDL, and FCPXML
- Timelines for any editor other than Resolve
- Legacy compatibility
- A provider or voice marketplace
- Broad pronunciation guarantees
- A production-permanence promise for the Preview model
