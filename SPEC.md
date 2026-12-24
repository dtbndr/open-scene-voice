# SceneVoice product boundary

SceneVoice is an open-source local CLI, Web Studio, and local MCP server for video creators and editors. Everything runs on the user's machine: users bring their own provider keys (BYOK) and any optional local voice or line-timing tools they choose to install (BYOLI; SceneVoice bundles no ML dependencies or local infrastructure).

The CLI is the contract: new capabilities arrive as CLI commands first, and both the local web client (`scenevoice web`) and the local stdio MCP server (`scenevoice mcp`) drive the CLI as isolated subprocesses. Exact commands, models, and flags live in [`docs/cli.md`](docs/cli.md), [`docs/local-tools.md`](docs/local-tools.md), and the test suite.

## Output

A scene-marked script becomes a pack folder (`DIR`) holding:

- `resolve_timeline.otio` — a DaVinci Resolve timeline with per-scene audio linked, pauses between clips, and scene and line markers already placed (written by `pack --editor resolve`);
- `audio/` — ordered per-scene WAV files that the timeline links to;
- `scene_manifest.csv` — the clips and the same scene and line markers, as a fallback for editors without timeline import.

Every pack includes ordered per-scene WAVs and `scene_manifest.csv` for any editor, plus `resolve_timeline.otio` for one-step DaVinci Resolve import when `--editor resolve` is passed. Line markers rely on `DIR/line_timings.json` written beforehand by `scenevoice align`; `pack` never calls `align` and writes scene markers only when timings are missing or stale.

### `scene_manifest.csv`

One header row, then one row per marker: for each scene in script order, its scene row followed by its placed line rows in time order. Every scene has a scene row; line rows appear only when line timings match the scene's current audio.

Times are in seconds with 3 decimal places and `.` as the decimal point. `timeline_s` uses the pack layout (clips back to back from `0` in script order, cut to whole 1/24 s frames with a 10-frame gap between clips); `offset_s` is clip-relative.

| Column | Scene row | Line row |
| --- | --- | --- |
| `scene` | 1-based scene number, in script order | the scene the line belongs to |
| `marker` | `scene` | `line` |
| `line` | empty | 1-based line number within the scene |
| `label` | scene label as written in the creator script | empty |
| `file` | WAV path (`audio/NNN.wav`), relative to the pack folder | the scene's WAV path |
| `duration_s` | WAV length, before the cut to whole frames | empty |
| `offset_s` | `0.000` | the line marker's place inside the clip |
| `timeline_s` | clip start on the pack layout | the line marker's place on the pack layout |
| `text` | the scene's clean spoken text (markup stripped) | the line's text |

Line rows record the placed marker position (rounded to the nearest 1/24 s frame, clamped inside the clip, and shifted to the next free frame on collision). A clip shorter than one frame leaves `offset_s` and `timeline_s` empty.

## Core invariants

- **One provider per script:** The TTS provider is inferred from `--model` (no `--provider` flag, no default model), and single-scene regeneration (`synth --scene N`) stays on the same provider; mixed-provider packs are unsupported.
- **Keys, tools, and workspace boundary:** Provider keys are stored per user and never served to the browser or MCP clients. Both `scenevoice web` and `scenevoice mcp` use only the per-user key file (ignoring provider key environment variables and `./.env`). `scenevoice mcp` exposes only read-only `keys_status`, `tools_status`, and `tools_check` (never `keys set`/`remove` or `tools set`/`remove`), confines all workspace file access and CLI paths to `--workspace` via a `dir_fd`-anchored handle, and refuses to start if the key file or tools file overlaps the workspace. Local starter (`scenevoice-local`) and loopback `local-http` paths send no saved keys, make no direct hosted calls, and never silently fall back to hosted providers.
- **Explicit confirmation before paid calls:** In the web client, every hosted synthesis, alignment, audition, beat-planning, and remote voice operation confirms scope before calling a provider. In `scenevoice mcp`, local and free operations run in one step while every hosted paid operation (`synth`, `speak`, `align`, `beats`, and hosted `voices` operations) requires explicit confirmation: via MCP elicitation when the client supports it, or via a single-use 5-minute `confirm_token` bound to canonical arguments and input SHA-256, with under-lock `--dry-run`/SHA-256 scope re-verification before spending quota. When an MCP host client lacks elicitation, the `confirm_token` two-step protocol enforces scope binding, single use, and freshness on the server, while human-in-the-loop approval of the second tool call relies on the host client's own tool-approval gate.
- **Deterministic snapshot:** `synth` works from the saved `plan` JSON alone (which keeps raw marked-up text verbatim) and never silently rewrites creator prose; explicit SceneVoice markup (`{{...}}`) is compiled deterministically for the target model at `synth`/`speak` time (see `docs/script-format.md`).

## Out of scope

- Inherited normalization, limiting, de-essing, defect flags, reports, and self-checks
- Master WAV, marker files in other editors' own formats, EDL, and FCPXML
- Timelines for any editor other than DaVinci Resolve
- Backward compatibility across releases (breaking changes are noted in [`docs/release-notes.md`](docs/release-notes.md))
- A provider or voice marketplace
- Broad pronunciation guarantees
- A production-permanence promise for Preview models
