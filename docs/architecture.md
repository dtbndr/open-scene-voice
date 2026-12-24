# SceneVoice architecture

High-level map of how SceneVoice fits together. Exact CLI options live in [`docs/cli.md`](cli.md), product boundaries in [`SPEC.md`](../SPEC.md), and behavioral contracts in `tests/`.

## Pipeline

The core pipeline is four deterministic stages run in order:

1. **`plan`** — parses a scene-marked Markdown script into UTF-8 JSON on stdout. The plan is the authoritative scene snapshot; original script text is never silently rewritten.
2. **`synth`** — synthesizes one 24 kHz mono WAV per scene (compiling portable `{{...}}` markup for the target model) into `DIR/audio/` and records provenance (model, voice, hashes, and any captured timings) in `DIR/synth_record.json`. Supports single-scene revisions via `--scene N`.
3. **`align`** — produces `DIR/line_timings.json` by reusing recorded provider timings when available, or running a local (`scenevoice-local` / `local-http`) or hosted aligner.
4. **`pack`** — writes `DIR/scene_manifest.csv` and, with `--editor resolve`, `DIR/resolve_timeline.otio` linking the WAVs with scene and line markers.

Side commands sit beside the pipeline without altering its handoff: `speak` (single-clip audition), `voices` (per-user Voice Library under `~/.config/scenevoice/voices/`), `beats` (optional sidecar visual beats JSON), `keys`, `tools`, `web`, and `mcp`.

## CLI-as-contract, shared runtime, local web client & MCP server

- **CLI first:** All synthesis, alignment, packing, and hosted provider calls live in the Python CLI (`src/scenevoice/`).
- **Shared runtime leaf (`src/scenevoice/runtime/`):** Holds subprocess and filesystem primitives shared by `web` and `mcp`: `child_env`, `cli_argv_prefix`, `run_cli`/`spawn_run`/`stop_process_group`, `make_launch_dir`/`remove_launch_dir`, `scrub_text`, workspace/key/tools path resolution and overlap checks, `RootHandle` (`dir_fd`-anchored confinement, `read_regular_bytes_safe`, `write_file_atomic_safe`, `verify_dir_tree_safe`), and Windows handle helpers. Import-direction tests (`tests/meta/test_import_direction.py`) keep `scenevoice.runtime` a strict leaf package importing only stdlib, `scenevoice.keys.key_names`, `scenevoice.tools.win_job`, and internal `scenevoice.runtime.*`.
- **Thin local server (`src/scenevoice/web/`):** `scenevoice web` runs a stdlib HTTP server bound strictly to `127.0.0.1` with a per-launch one-time token, `HttpOnly` session cookie, strict `Host`/`Origin` checks, and security headers. It spawns CLI subcommands as isolated subprocesses via `scenevoice.runtime`, strips provider key environment variables so only the per-user key file is used, and reads structured JSON progress events (`--progress json` on stderr). One job runs at a time; cancelling terminates the child process group. `scenevoice.web` never imports `scenevoice.mcp` or CLI feature packages.
- **Local stdio MCP server (`src/scenevoice/mcp/`):** `scenevoice mcp` runs an `MCPServer` over pure JSON-RPC stdio (`workspace.py`, `confirm.py`, `runner.py`, `server.py`, `tools_*.py`), delegating every operation to isolated CLI subprocesses via `scenevoice.runtime`. It confines workspace access via `RootHandle`, exposes read-only `keys_status`/`tools_status`/`tools_check`, gates hosted paid calls with hybrid MCP elicitation or single-use 5-minute `confirm_token` plus under-lock `--dry-run`/SHA-256 re-verification, and scrubs host paths. Import-direction tests keep `scenevoice.mcp` importing only stdlib, `mcp.*`, `pydantic`, `scenevoice.runtime.*`, and internal `scenevoice.mcp.*` — never `scenevoice.web`, `scenevoice.cli`, `scenevoice.keys`, `scenevoice.tools`, or pipeline packages directly.
- **Static browser UI (`ui/`):** A SvelteKit 5 + Tailwind v4 + Skeleton 5 SPA built into static assets served from memory by the Python server. Pages delegate state to per-area controllers under `ui/src/lib/` and follow server-provided availability flags rather than duplicating business rules.
- **No keys in the browser or MCP clients:** Provider credentials are written to the per-user key file over stdin (CLI or Web Studio) and never returned by API routes, MCP tools, or logs.

## Local tools boundary (BYOLI)

SceneVoice declares zero ML dependencies. Offline voices, cloning, and Whisper line timing are provided either by:

- **`scenevoice-local`** (`packages/scenevoice-local/`): an optional companion package auto-detected on `PATH`, spawned on demand over loopback HTTP for a run, and torn down on exit.
- **`local-http`**: an external OpenAI-compatible loopback server configured via `scenevoice tools`.

Neither path reads saved provider keys or falls back to hosted providers.

## Repository layout

| Path | Role |
| --- | --- |
| `src/scenevoice/` | Core Python package (CLI commands, portable markup, provider registry, alignment, OTIO packing, Voice Library, shared runtime, local web server, local MCP server) |
| `ui/` | Local Web Studio SvelteKit frontend (built into the `scenevoice` wheel) |
| `packages/scenevoice-local/` | Optional offline companion package (ONNX TTS packs, cloning, Whisper ASR) |
| `site/` | Public website (`voiceyourscenes.com`) |
| `docs/` | User-facing guides (`install.md`, `script-format.md`, `local-tools.md`, `cli.md`, `release-notes.md`) and this overview |
| `tests/` | Authoritative behavioral and security test suite (all tests run offline using fixtures) |
