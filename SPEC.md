# SceneVoice product boundary

The `audio/` folder layout and the optional Resolve timeline below were reopened on 2026-10-07. The `audio/` folder layout (WS22) and the `pack --editor resolve` timeline with scene markers (WS23) are implemented; the line markers, check 4a and the `NOTE` lines are implemented in WS25, and `scenevoice align` is built in WS25 (offline) and was live-accepted in WS26 (2026-10-09, with a real key and in DaVinci Resolve 21.1.1); its record path (check 5a, start times from `DIR/synth_record.json` for ElevenLabs scenes) is built in WS32 and was accepted offline on the R2 pack. Since WS57, `scene_manifest.csv` also carries the scene and line markers, one row per marker, so an editor without a supported timeline can place them by hand. `synth`, `align` and `pack` are described in `docs/cli.md` and pinned by their tests.

## Product direction

SceneVoice is open source for self-use by video creators and editors, alongside the done-for-you Voice Your Scenes service.

Release 2 is in scope: a local web client over the CLI, so creators who do not work in a terminal can run the same plan, synth, align and pack work in a browser. Everything runs on the user's machine, and the CLI keeps its existing capabilities unchanged and remains the contract the web client works through. Users bring their own provider keys (and any local voice or line-timing tools they choose to install; SceneVoice bundles no local infrastructure), stored per user on their machine and never shown back in the browser. New capabilities arrive as CLI commands first. `scenevoice beats` is a CLI-only command: it asks a hosted language model, through OpenRouter, to describe each scene's visual beats from the saved script into a separate sidecar file that is not part of the script, the pack or the timeline; the script text leaves the machine for OpenRouter and the call uses provider quota.

## Output

A scene-marked creator script becomes a pack folder (`DIR`) holding:

- `resolve_timeline.otio`, a DaVinci Resolve timeline with the scene audio linked, the pauses between clips and scene and line markers already placed, so an editor imports it in one step (written by `pack --editor resolve`);
- ordered per-scene WAVs in an `audio/` folder, which the timeline links to;
- `scene_manifest.csv`, the clips and the same scene and line markers, for editors the timeline does not cover.

The timeline is the product; the WAVs and the manifest are what it is built from and the fallback for other editors. Without `--editor resolve` the pack is the WAVs plus the manifest. The line markers rest on line timings that `scenevoice align [PLAN] DIR` writes to `DIR` beforehand (it has no language option; `--aligner local` selects the local starter `scenevoice-local` aligner and `--aligner local-http` selects an operator-configured loopback ASR server, see `docs/cli.md`); `pack` itself never calls `align`. Every `pack` run reads `DIR/line_timings.json`: a scene gets line markers only when its timings match its current audio. Without the file, or with one it cannot use, plain `pack` notes it and writes scene markers only; `--editor resolve` does the same: it notes it and writes scene markers only.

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

## Quick audition

Creators can audition any local or hosted voice, model, and style before writing a scene-marked script or committing quota to a full project:

- **`scenevoice speak`** (`scenevoice speak [TEXT] --model MODEL --voice VOICE [--instruction TEXT] --out FILE [--progress text|json]`) synthesizes a single short passage (up to 1,000 characters, from the positional argument or stdin) and writes one WAV atomically to `--out` without creating a project, plan, `synth_record.json`, or pack. It uses the same `--model` provider inference, voice/instruction validation (including `--voice custom:<slug>` zero-shot cloning on `local-pocket`, cloning `local-custom`, `local-http`, `fish-audio/s3-pro`, custom OpenRouter `author/slug` models, and ElevenLabs-linked custom voices), key precedence, and local/hosted boundaries as `synth`, and never requests word timestamps.
- **Web client `/try`, `/voices`, and inline Voice auditioning**: the top-level `/try` screen (**Try** in the top navigation bar) lets a user type or edit a short sample, pick any local or hosted model/voice/style (including Voice Library clips on local and hosted cloning models — `local-pocket`, cloning `local-custom`, `local-http`, OpenRouter `fish-audio/s3-pro` and custom `author/slug`, and ElevenLabs-linked custom voices — with **Server voice** / **Cloned voice**, **Preset voice** / **Cloned voice**, or **Voice ID** / **Cloned voice** switches on dual-mode models), and play the clip in the browser without creating a project or learning `## ` scene headings. The top-level `/voices` screen (**Voices**) manages the per-user Voice Library: upload audio, record from the microphone, generate via loopback VoiceDesign or hosted ElevenLabs Voice Design (with multi-preview playback and local or remote-linked save), upload/unlink/remote-delete ElevenLabs Instant Voice Clones, preview, delete, and hand off directly to `/try`. Each project's **Voice** screen also embeds an inline **Test this voice** panel (prefilled from Scene 1's body text, hidden when locked or while voicing). Hosted auditions and hosted Voice Library operations (ElevenLabs Voice Design, save-remote, IVC upload, and remote delete) require explicit confirmation before calling the provider; local auditions and loopback VoiceDesign run with no saved keys. Audition and VoiceDesign preview clips are ephemeral (`<launch_dir>/audition/`, `<launch_dir>/voice-design/`) and removed when `scenevoice web` stops.

## Provider

The TTS provider is inferred from the required `--model` choice on `synth` (`synth --voice`, `synth --model`); there is no `--provider` flag and no default model (see `docs/cli.md` and its tests). Each script, hence each pack, is voiced by one provider, chosen for the script, and `synth --scene N` uses the same provider; mixed-provider packs are unsupported.

**Hosted TTS (BYOK):**

- **OpenRouter** — posts JSON to `POST https://openrouter.ai/api/v1/audio/speech` with `OPENROUTER_API_KEY` and `response_format: "pcm"`, writing 24 kHz mono 16-bit WAV (bit-exact WAV framing on the 24 kHz mono fast path; pure format conversion without loudness processing when non-24 kHz or stereo PCM is returned). Curated presets are `google/gemini-3.8-flash-tts` and `google/gemini-3.8-flash-lite-tts` (the 30 prebuilt Gemini TTS voices, 8,000 UTF-8 byte cap) and `fish-audio/s3-pro` (cloning-only: requires `--voice custom:<slug>` from the per-user Voice Library, sending base64 WAV `input_references` and optional transcript, 10,000-character cap); any other OpenRouter `author/slug` TTS model is supported as an escape hatch (dual-mode: free-form voice name or `--voice custom:<slug>`, 10,000-character cap). During `synth` (never `speak`), OpenRouter requests `timestamp_granularities: ["word"]` and stores captured word timings as `WordAlignment` (`{"text", "words"}`) in `synth_record.json`'s `alignment` field (retrying once without timestamps and latching off for the rest of the run on `400`/`404`/`422`; keeping valid audio with `alignment: null` if a `200 application/json` response lacks usable `words`). `--instruction` is supported; there is no `--language` flag. Each scene is recorded in `DIR/synth_record.json` with the 6-field schema (`ordinal`, `sha256`, `voice`, `model`, `instruction`, `alignment`, plus optional `custom_model` for `local-custom`, `voice_ref_sha256` and `voice_ref_text` provenance for `custom:<slug>` voices, and `elevenlabs_voice_id` for linked ElevenLabs custom voices).
- **Deepgram** — posts JSON (`{"text": ...}`) to `POST https://api.deepgram.com/v1/speak` (`deepgram-aura-2`, `aura-2-*` voice slugs) or `POST https://api.deepgram.com/v2/speak` (`deepgram-flux`, `flux-*` voice slugs) with `DEEPGRAM_API_KEY` (`Authorization: Token <key>`) and `encoding=linear16&container=none&sample_rate=24000`, writing 24 kHz mono 16-bit WAV. Enforces a 2,000-character scene cap, does not accept `--instruction`, and routes to hosted OpenRouter alignment by default (`--aligner local` and `--aligner local-http` remain available).
- **ElevenLabs** — `eleven_flash_v2_5` and `eleven_v4`, with `ELEVENLABS_API_KEY`, accepting either an ElevenLabs voice ID or `--voice custom:<slug>` for a Voice Library entry linked to ElevenLabs (recording `elevenlabs_voice_id` and `voice_ref_sha256` provenance in `synth_record.json` and failing closed if the local reference WAV drifted). Hosted Voice Design (`scenevoice voices design --provider elevenlabs`, `scenevoice voices save-design`) and Instant Voice Cloning (`scenevoice voices upload`, `scenevoice voices unlink --delete-remote`, `scenevoice voices remove --delete-remote`) also use `ELEVENLABS_API_KEY` (requiring the `text_to_speech`, `voice_generation`, and `voices_write` API key scopes; see `docs/cli.md`). In Web Studio, every hosted ElevenLabs voice design, remote save, IVC upload, and remote delete requires explicit confirmation before calling the provider.

**Local TTS and ASR (BYOLI — SceneVoice installs and downloads nothing):**

- **Local starter (`scenevoice-local`)** — an optional, separately installed companion package (`scenevoice_local-*.whl`) that SceneVoice auto-detects on `PATH` and starts on demand over loopback HTTP per run (tearing it down on exit or cancellation). Supports built-in offline ONNX voice packs (`--model local-kokoro`, `--model local-kitten`, `--model local-piper`), zero-shot offline voice cloning (`--model local-pocket` using `--voice custom:<slug>` from the per-user Voice Library managed by `scenevoice voices {list,add,show,remove}` under `~/.config/scenevoice/voices/` or `SCENEVOICE_VOICES_DIR`, requiring no `espeak-ng`), custom local voice packs (`--model local-custom` with `SCENEVOICE_LOCAL_TTS_MODEL`, including cloning-capable custom models), and offline Whisper `base.en` line timing (`--aligner local`). SceneVoice declares zero ML dependencies, sends no saved API keys, makes no network or hosted calls, and never falls back to hosted OpenRouter.
- **Local HTTP TTS** (`--model local-http`) — posts `POST /v1/audio/speech` (returning WAV) to an operator-configured loopback URL (`SCENEVOICE_LOCAL_HTTP_URL`, optional `SCENEVOICE_LOCAL_HTTP_MODEL`, default `tts-1`), supporting both pre-built server voices and zero-shot cloning (`--voice custom:<slug>` from the Voice Library). Local prompt-based VoiceDesign (`scenevoice voices design`, defaulting to `--provider local-http`, and the Local HTTP option on `/voices` in the web client) posts `POST /v1/audio/speech` to `SCENEVOICE_LOCAL_HTTP_DESIGN_URL` (falling back to `SCENEVOICE_LOCAL_HTTP_URL`) with `SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL`. SceneVoice sends no saved API keys, makes no direct hosted TTS call, and posts script text only to that loopback URL; the operator verifies where the configured server computes and whether it incurs charges (`tools check` proves reachability only).
- **Local HTTP ASR** (`--aligner local-http`) — posts `POST /v1/audio/transcriptions` (returning JSON word timestamps) to an operator-configured loopback URL (`SCENEVOICE_LOCAL_HTTP_ASR_URL`, falling back to `SCENEVOICE_LOCAL_HTTP_URL` when unset; optional `SCENEVOICE_LOCAL_HTTP_ASR_MODEL`, default `whisper-1`). SceneVoice sends no saved API keys, never falls back to hosted OpenRouter, and posts scene audio only to that loopback URL (`tools check --tool local-http-asr` proves reachability only).

**Alignment and beats:**

- **Local starter providers (`local-kokoro`, `local-kitten`, `local-piper`, `local-pocket`, `local-custom`)** default to `--aligner local` (`scenevoice-local`) unless another `--aligner` is given.
- **Local HTTP (`local-http`)** defaults to `--aligner local-http` (`local-http-asr`) unless another `--aligner` is given.
- **OpenRouter** (using the same `OPENROUTER_API_KEY`) also powers `align` and `beats`:
  - `align` reuses captured `DIR/synth_record.json` timings at no cost for both ElevenLabs scenes and OpenRouter scenes with `WordAlignment` (`{"text", "words"}`), and uses `openai/whisper-large-v3-turbo` for hosted scenes without record start times, unless `--aligner local` or `--aligner local-http` is given (see `docs/cli.md`). If a scene with recorded alignment (ElevenLabs or OpenRouter `WordAlignment`) has recorded text that differs from the plan and no `--aligner` is given, the run stops without reading a key or sending audio until the user runs `synth --scene N` again or passes `--aligner local`, `--aligner local-http`, or `--aligner openrouter`.
  - `beats` uses a chat model chosen by `--model`.

## Out of scope

- Inherited normalization, limiting, de-essing, defect flags, reports, and self-checks
- Master WAV, marker files in other editors' own formats, EDL, and FCPXML
- Timelines for any editor other than Resolve
- Legacy compatibility
- A provider or voice marketplace
- Broad pronunciation guarantees
- A production-permanence promise for the Preview model
