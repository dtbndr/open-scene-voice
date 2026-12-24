<!-- Generated from `scenevoice <command> --help` by a maintainer script. Do not edit by hand. -->

# SceneVoice command reference

A quick lookup for every command. `scenevoice <command> --help` is the source of truth; the option text below is copied from it. To install, see [install.md](install.md). For the script format, see [script-format.md](script-format.md). For a first run, see the [README](../README.md).

## Commands

| Command | What it does |
| --- | --- |
| [`scenevoice plan`](#scenevoice-plan) | Check a script and print its scene plan as JSON. |
| [`scenevoice synth`](#scenevoice-synth) | Voice each scene with a text-to-speech provider. |
| [`scenevoice speak`](#scenevoice-speak) | Voice one short clip directly to a single WAV file. |
| [`scenevoice align`](#scenevoice-align) | Write line timings for the line markers. |
| [`scenevoice pack`](#scenevoice-pack) | Write the scene manifest and the DaVinci Resolve timeline. |
| [`scenevoice beats`](#scenevoice-beats) | Split each scene into visual beats with one OpenRouter call. |
| [`scenevoice keys`](#scenevoice-keys) | Manage the per-user key file. |
| [`scenevoice keys status`](#scenevoice-keys-status) | Show which keys are saved. |
| [`scenevoice keys set`](#scenevoice-keys-set) | Save one key, reading the value from standard input. |
| [`scenevoice keys remove`](#scenevoice-keys-remove) | Remove one key from the key file. |
| [`scenevoice tools`](#scenevoice-tools) | Show and set up the local tools you installed. |
| [`scenevoice tools status`](#scenevoice-tools-status) | Show which tools are present and what is set. |
| [`scenevoice tools check`](#scenevoice-tools-check) | Test each local tool. |
| [`scenevoice tools set`](#scenevoice-tools-set) | Save one tool setting. |
| [`scenevoice tools remove`](#scenevoice-tools-remove) | Remove one tool setting. |
| [`scenevoice voices`](#scenevoice-voices) | Manage reusable reference voices in the per-user voice library. |
| [`scenevoice voices list`](#scenevoice-voices-list) | List saved reference voices as JSON. |
| [`scenevoice voices add`](#scenevoice-voices-add) | Normalize and save a reference WAV in the voice library. |
| [`scenevoice voices show`](#scenevoice-voices-show) | Show metadata for one saved reference voice as JSON. |
| [`scenevoice voices remove`](#scenevoice-voices-remove) | Delete one saved reference voice from the voice library. |
| [`scenevoice voices design`](#scenevoice-voices-design) | Generate a reference voice from a text prompt via local HTTP or ElevenLabs VoiceDesign. |
| [`scenevoice voices save-design`](#scenevoice-voices-save-design) | Save a picked ElevenLabs Voice Design preview to ElevenLabs and the voice library. |
| [`scenevoice voices upload`](#scenevoice-voices-upload) | Upload a saved local voice to ElevenLabs Instant Voice Cloning and link it. |
| [`scenevoice voices unlink`](#scenevoice-voices-unlink) | Remove the ElevenLabs voice link from a saved voice. |
| [`scenevoice web`](#scenevoice-web) | Open SceneVoice in your browser (this computer only). |
| [`scenevoice mcp`](#scenevoice-mcp) | Run the local MCP server over stdio for MCP clients on this computer. |

## Pipeline order

Run `plan`, `synth`, `align` and `pack` in that order, passing the plan file to each and the same output folder to all but `plan`, which takes none. `align` is only needed for line markers. `plan` and `pack` run on this computer and cost nothing; `synth` uses provider quota (except with Local starter or Local HTTP), and so does `align` for each scene it has to transcribe (normally Deepgram scenes and OpenRouter scenes without captured word timings; ElevenLabs scenes and OpenRouter scenes with captured word timings are normally read from `synth_record.json` at no cost).

```bash
scenevoice plan script.md > plan.json
scenevoice synth plan.json --out out --voice Leda --model google/gemini-3.8-flash-lite-tts
scenevoice align plan.json out
scenevoice pack plan.json out --editor resolve
```

## Keys

Hosted commands need provider keys. Each key is taken from the environment first, then the per-user key file, then `./.env`. Run `scenevoice keys status` to see which keys the key file holds (it never prints a value), and `scenevoice keys set NAME` to add one. `scenevoice web` and `scenevoice mcp` use only the key file.

## scenevoice plan

Reads a scene-marked script (see [script-format.md](script-format.md)) and prints the scene plan as JSON on standard output. Run it first: every later command reads the plan, so keep the file. It also tells you early if the script has a problem. It runs on this computer only, needs no key, makes no provider call and costs nothing.

Example:

```bash
scenevoice plan script.md > plan.json
```

Options, copied from `--help`:

```text
usage: scenevoice plan [-h] [--progress {text,json}] file_path

positional arguments:
  file_path             path to the plan script

options:
  -h, --help            show this help message and exit
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
```

## scenevoice synth

Turns each scene of the plan into one WAV file in `OUT/audio` and keeps a `synth_record.json` in `OUT` itself. The provider is chosen by `--model`: `google/gemini-3.8-flash-tts`, `google/gemini-3.8-flash-lite-tts`, `fish-audio/s3-pro` (cloning-only: requires `--voice custom:<slug>` from your per-user Voice Library, sending base64 WAV `input_references` and optional transcript, recording `voice_ref_sha256` and `voice_ref_text` provenance in `synth_record.json`), or any other OpenRouter `author/slug` TTS model (accepting either a voice name or `--voice custom:<slug>`) use OpenRouter (posting `response_format: "pcm"` and `timestamp_granularities: ["word"]` to `POST https://openrouter.ai/api/v1/audio/speech` and writing 24 kHz mono 16-bit WAV; captured word timings are saved in `synth_record.json` for free reuse in `align`, retrying once without timestamps for models that do not support them), `deepgram-aura-2` (`POST https://api.deepgram.com/v1/speak`, `aura-2-*` voice slugs) and `deepgram-flux` (`POST https://api.deepgram.com/v2/speak`, `flux-*` voice slugs) use Deepgram (posting `{"text": ...}` with `encoding=linear16&container=none&sample_rate=24000`, writing 24 kHz mono 16-bit WAV, at most 2000 characters per scene), `eleven_flash_v2_5` and `eleven_v4` use ElevenLabs (accepting either an ElevenLabs voice ID or `--voice custom:<slug>` for a Voice Library entry linked to ElevenLabs via `voices upload` or `voices save-design`, recording `elevenlabs_voice_id` and `voice_ref_sha256` in `synth_record.json` and failing closed if the local reference WAV changed), `local-kokoro`, `local-kitten`, `local-piper`, `local-pocket` and `local-custom` run offline on this computer via the `scenevoice-local` companion (at most 2500 characters per scene; `local-pocket` performs zero-shot voice cloning with `--voice custom:<slug>` from your per-user Voice Library and records reference audio provenance `voice_ref_sha256` and `voice_ref_text` in `synth_record.json`; `local-custom` uses `SCENEVOICE_LOCAL_TTS_MODEL`), and `local-http` posts to your loopback Local HTTP server (accepting either a pre-built voice name or `--voice custom:<slug>` for zero-shot voice cloning from your per-user Voice Library, recording `voice_ref_sha256` and `voice_ref_text` provenance in `synth_record.json`). Use one provider for a whole script. With OpenRouter, Deepgram or ElevenLabs this command makes hosted calls and uses provider quota, one call per scene; `--scene N` redoes a single scene with one call (repeatable: `--scene 1 --scene 3` voices multiple scenes in one run). OpenRouter needs `OPENROUTER_API_KEY`; Deepgram needs `DEEPGRAM_API_KEY`; ElevenLabs needs `ELEVENLABS_API_KEY` (requires `text_to_speech` scope; Voice Design and IVC commands also use `voice_generation` and `voices_write`). Each key is read from the environment, then the key file (`scenevoice keys status`), then `./.env`. Local starter and Local HTTP need no key. `--instruction` is for OpenRouter and `local-http` only. `--model local-http` sends no saved API keys, makes no direct hosted call, and posts script text only to your configured loopback URL (`SCENEVOICE_LOCAL_HTTP_URL`, optional model name via `SCENEVOICE_LOCAL_HTTP_MODEL`, default `tts-1`, at most 2500 characters per scene); you verify what your server runs and whether it incurs charges (`tools check` verifies HTTP reachability only). The 30 prebuilt Gemini voices (for `google/gemini-3.8-flash-tts` and `google/gemini-3.8-flash-lite-tts`) are: `Achernar`, `Achird`, `Algenib`, `Algieba`, `Alnilam`, `Aoede`, `Autonoe`, `Callirrhoe`, `Charon`, `Despina`, `Enceladus`, `Erinome`, `Fenrir`, `Gacrux`, `Iapetus`, `Kore`, `Laomedeia`, `Leda`, `Orus`, `Puck`, `Pulcherrima`, `Rasalgethi`, `Sadachbia`, `Sadaltager`, `Schedar`, `Sulafat`, `Umbriel`, `Vindemiatrix`, `Zephyr`, `Zubenelgenubi`. Pass `--dry-run` to run read-only offline preflight checks (verifying required provider credentials locally for hosted models while reading no keys for local models) and print a JSON summary to standard output without printing or sending keys, creating files, spawning local servers, or calling providers; output directory creation and writability are checked during real execution. The options are in the `--help` text below.

Example:

```bash
# Local starter (offline, after `scenevoice-local setup`)
scenevoice synth plan.json --out out --voice af_heart --model local-kokoro

# OpenRouter (curated Gemini preset)
scenevoice synth plan.json --out out --voice Leda --model google/gemini-3.8-flash-lite-tts

# OpenRouter (hosted voice cloning via Fish Audio S3 Pro)
scenevoice synth plan.json --out out --voice custom:narrator --model fish-audio/s3-pro

# Deepgram (Aura-2)
scenevoice synth plan.json --out out --voice aura-2-thalia-en --model deepgram-aura-2

# ElevenLabs (voice ID or linked Voice Library slug)
scenevoice synth plan.json --out out --voice <voice-id> --model eleven_flash_v2_5
```

Options, copied from `--help`:

```text
usage: scenevoice synth [-h] --out OUT --voice VOICE --model MODEL [--instruction INSTRUCTION]
                        [--scene N] [--strict-markup] [--dry-run] [--progress {text,json}]
                        [plan]

positional arguments:
  plan                  plan JSON file (default: stdin)

options:
  -h, --help            show this help message and exit
  --out OUT             output directory DIR; the WAV files are written to DIR/audio
  --voice VOICE         voice: with google/gemini-3.8-flash-tts or google/gemini-3.8-flash-lite-
                        tts on OpenRouter, one of the 30 prebuilt Gemini voices (default in Web
                        UI: Leda); with fish-audio/s3-pro on OpenRouter, custom:<slug> from
                        `scenevoice voices`; with another OpenRouter author/slug model, either a
                        voice name accepted by that model (checked as non-blank) or custom:<slug>
                        from `scenevoice voices`; with deepgram-aura-2, an aura-2-* voice slug
                        (e.g. aura-2-thalia-en); with deepgram-flux, a flux-* voice slug (e.g.
                        flux-haley-en); with an ElevenLabs model, an ElevenLabs voice ID (checked
                        only as non-blank) or custom:<slug> from `scenevoice voices`; with a Local
                        starter model (local-kokoro, local-kitten, local-piper, local-custom), one
                        of the speakers discovered for that model by scenevoice-local; with local-
                        pocket (or a cloning local-custom model), custom:<slug> from `scenevoice
                        voices`; with local-http, either a pre-built voice name accepted by your
                        server (checked only as non-blank) or custom:<slug> from `scenevoice
                        voices`
  --model MODEL         TTS model (required, no default); the provider is inferred from it:
                        google/gemini-3.8-flash-tts, google/gemini-3.8-flash-lite-tts, fish-
                        audio/s3-pro, or any OpenRouter author/slug TTS model ID use OpenRouter
                        (OPENROUTER_API_KEY), deepgram-aura-2 and deepgram-flux use Deepgram
                        (DEEPGRAM_API_KEY), eleven_flash_v2_5 and eleven_v4 use ElevenLabs, local-
                        kokoro, local-kitten, local-piper, local-pocket and local-custom run
                        offline on this computer via the scenevoice-local companion (local-custom
                        uses SCENEVOICE_LOCAL_TTS_MODEL), local-http posts to your loopback server
                        at SCENEVOICE_LOCAL_HTTP_URL (SceneVoice sends no saved API keys, makes no
                        direct hosted call, and posts only to loopback; you verify what your
                        server runs and whether it charges; optional model name via
                        SCENEVOICE_LOCAL_HTTP_MODEL)
  --instruction INSTRUCTION
                        delivery style instruction for providers that support it (OpenRouter,
                        local-http; no default: omit it for no style); write --instruction=TEXT
                        when TEXT starts with '-'
  --scene N             regenerates only scene N with one provider call and replaces
                        DIR/audio/NNN.wav (repeatable: --scene 1 --scene 3); --out and DIR/audio
                        must already exist; pass the original --voice, --model and --instruction
                        again (they are checked against DIR/synth_record.json)
  --strict-markup       fail preflight if any target scene uses markup tags unsupported by --model
  --dry-run             run preflight validation and print a JSON summary to stdout without
                        writing files or calling providers
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
```

## scenevoice speak

Auditions a voice, model, and optional `--instruction` on up to 1000 characters of text (passed as a positional argument or piped as UTF-8 on standard input when omitted or `-`), and writes one 24 kHz mono 16-bit WAV file atomically to `--out FILE` without creating a pack folder or `synth_record.json`. `speak` does not request word timestamps. Existing regular files at `--out` are overwritten atomically; directories, symlinks, non-regular files, missing parents, and the active key file are refused. Hosted models (`OpenRouter`, `Deepgram`, `ElevenLabs`, including `--voice custom:<slug>` on `fish-audio/s3-pro`, custom OpenRouter `author/slug` models, and ElevenLabs-linked custom voices) make one hosted call and use provider quota; Local starter (including `local-pocket` zero-shot cloning with `--voice custom:<slug>`) and Local HTTP (including `--voice custom:<slug>` zero-shot cloning) run locally without keys. Pass `--dry-run` to run read-only offline preflight checks (verifying required provider credentials locally for hosted models while reading no keys for local models) and print a JSON summary to standard output without printing or sending keys, writing files, spawning local servers, or calling providers; output directory creation and writability are checked during real execution. The options are in the `--help` text below.

Example:

```bash
# Local starter (offline, after `scenevoice-local setup`)
scenevoice speak "Testing this voice." --out test.wav --voice af_heart --model local-kokoro

# OpenRouter via stdin with a style instruction
printf 'Testing this voice.' | scenevoice speak - --out test.wav --voice Leda --model google/gemini-3.8-flash-lite-tts --instruction "warm and conversational"
```

Options, copied from `--help`:

```text
usage: scenevoice speak [-h] --out FILE --voice VOICE --model MODEL [--instruction INSTRUCTION]
                        [--strict-markup] [--dry-run] [--progress {text,json}]
                        [text]

positional arguments:
  text                  text to speak (up to 1000 characters; omit or pass '-' to read UTF-8 from
                        stdin)

options:
  -h, --help            show this help message and exit
  --out FILE            output WAV file path (atomically overwrites an existing regular file;
                        refuses directories, symlinks, and the active key file)
  --voice VOICE         voice name or ID for the selected --model (same rules as `scenevoice
                        synth`)
  --model MODEL         TTS model (required, no default); provider is inferred from it (same rules
                        as `scenevoice synth`)
  --instruction INSTRUCTION
                        delivery style instruction for providers that support it (OpenRouter,
                        local-http; no default: omit it for no style); write --instruction=TEXT
                        when TEXT starts with '-'
  --strict-markup       fail preflight if the text uses markup tags unsupported by --model
  --dry-run             run preflight validation and print a JSON summary to stdout without
                        writing files or calling providers
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
```

## scenevoice align

Writes `line_timings.json` in the pack folder, which `pack --editor resolve` uses for line markers. For ElevenLabs scenes and for OpenRouter scenes whose `synth_record.json` holds captured word timings (`WordAlignment`), the start times are normally read from `synth_record.json`, at no cost, with no key and no call. With no `synth_record.json` file, every scene is transcribed like a Deepgram scene or an OpenRouter scene without captured word timings. A scene with recorded alignment (ElevenLabs or OpenRouter) whose recorded text does not match the script (it was edited after voicing; `eleven_v4` audio tags or normalised text may also cause this) stops the run when you give no `--aligner`, and nothing is sent: run `synth --scene N` again, or pass `--aligner local` (offline `scenevoice-local` ASR), `--aligner local-http` (loopback Local HTTP ASR server), or `--aligner openrouter` to transcribe it. Each hosted transcribed scene is one OpenRouter Whisper call, which uses provider quota and needs `OPENROUTER_API_KEY`. With `--aligner local`, SceneVoice runs `scenevoice-local` ASR offline on demand (`scenevoice-local setup`) with no saved API keys and no hosted call (it fails cleanly if `scenevoice-local` ASR is not ready, and never falls back to Local HTTP or OpenRouter). With `--aligner local-http`, SceneVoice posts each scene WAV to your configured loopback ASR server (`SCENEVOICE_LOCAL_HTTP_ASR_URL`, falling back to `SCENEVOICE_LOCAL_HTTP_URL`; optional model via `SCENEVOICE_LOCAL_HTTP_ASR_MODEL`, default `whisper-1`) with no saved API keys and no hosted call (it fails cleanly if no loopback URL is set, and never falls back to Local starter or OpenRouter). Without `--aligner`, scenes of a Local starter pack route to `scenevoice-local` ASR and scenes of a Local HTTP pack route to Local HTTP ASR; `--aligner openrouter` transcribes them with one hosted call per scene instead (it needs the key and uses quota). Run it after `synth` and before `pack`. Pass `--dry-run` to run read-only offline preflight checks (verifying required provider credentials locally when hosted transcription is needed while reading no keys for local or record-only runs) and print a JSON summary to standard output without printing or sending keys, writing files, spawning local servers, or calling aligners; output directory creation and writability are checked during real execution. Its behaviour is pinned by the tests under `tests/align` and `tests/cli`.

Example:

```bash
scenevoice align plan.json out
```

Options, copied from `--help`:

```text
usage: scenevoice align [-h] [--progress {text,json}] [--aligner {openrouter,local,local-http}] [--dry-run] [PLAN] DIR

Writes DIR/line_timings.json. Start times come from DIR/synth_record.json where the contract
allows it, and otherwise from one hosted OpenRouter transcription call per transcribed scene,
which needs OPENROUTER_API_KEY (from the environment, the key file or .env; see "scenevoice
keys"). With --aligner local those scenes are aligned offline on your computer via the scenevoice-
local companion (requires `scenevoice-local setup`), with no key and no hosted call. With
--aligner local-http those scenes are aligned via your configured loopback Local HTTP ASR server
(SCENEVOICE_LOCAL_HTTP_ASR_URL, or SCENEVOICE_LOCAL_HTTP_URL; optional model
SCENEVOICE_LOCAL_HTTP_ASR_MODEL, default whisper-1) instead, with no key and no hosted call.
Without --aligner, scenes of a Local starter pack route to scenevoice-local and scenes of a Local
HTTP pack route to Local HTTP ASR; --aligner openrouter transcribes them with one hosted call per
scene instead. Without --aligner, an ElevenLabs scene whose recorded text differs from the plan
stops the run; --aligner local, local-http, or openrouter times it.

positional arguments:
  [PLAN] DIR            optional plan JSON file (default: stdin), then the pack folder holding the
                        WAV files in DIR/audio

options:
  -h, --help            show this help message and exit
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
  --aligner {openrouter,local,local-http}
                        openrouter transcribes each scene with one hosted call; local aligns each
                        scene offline via scenevoice-local ASR; local-http aligns each scene via
                        your configured loopback Local HTTP ASR server
                        (SCENEVOICE_LOCAL_HTTP_ASR_URL or SCENEVOICE_LOCAL_HTTP_URL). Without the
                        flag, scenes of a local-voice pack route to that pack's local aligner, and
                        an ElevenLabs scene whose recorded text differs from the plan stops the
                        run.
  --dry-run             run preflight validation and print a JSON summary to stdout without
                        writing files or calling aligners
```

## scenevoice pack

Writes `scene_manifest.csv` beside the audio folder and, with `--editor resolve`, `resolve_timeline.otio` with the scene audio linked and the scene markers set. Line markers come from a fresh `line_timings.json` (run `align` first) and go in both files: the manifest has one row per marker, a scene row for every scene and a line row for each placed line, with times in the clip and on the pack layout. Without `line_timings.json`, or with one it cannot use, plain `pack` prints a `NOTE` and writes scene rows only; so does `--editor resolve` (it never fails on that file). It runs on this computer only, needs no key, makes no provider call and costs nothing. The columns are in [SPEC.md](../SPEC.md).

Example:

```bash
scenevoice pack plan.json out --editor resolve
```

Options, copied from `--help`:

```text
usage: scenevoice pack [-h] [--progress {text,json}] [--editor {resolve}] [PLAN] DIR

positional arguments:
  [PLAN] DIR            optional plan JSON file (default: stdin), then the directory holding the
                        WAV files in DIR/audio

options:
  -h, --help            show this help message and exit
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
  --editor {resolve}    also write resolve_timeline.otio (audio, scene and line markers) for
                        DaVinci Resolve
```

## scenevoice beats

Optional. Splits each scene of a script into visual beats and writes them to a JSON sidecar file that is never part of the script, the plan or the pack. It sends the script text to OpenRouter in one hosted call, uses provider quota and needs `OPENROUTER_API_KEY`. It never overwrites an existing file. The call is charged even when the reply cannot be used.

Example:

```bash
scenevoice beats script.md --model <openrouter-model> --out beats.json
```

Options, copied from `--help`:

```text
usage: scenevoice beats [-h] --out FILE --model MODEL [--progress {text,json}] SCRIPT

Splits each scene of a script into visual beats and writes them to a JSON sidecar file with one
hosted OpenRouter chat call. The script text is sent to OpenRouter and uses provider quota; this
needs OPENROUTER_API_KEY (from the environment, the key file or .env; see "scenevoice keys"). It
never overwrites an existing file. The sidecar is not part of the script. If the reply fails its
checks or is cut off at the length limit, it is saved as raw text, the command exits 1, and the
file is not usable beats. A paid call is used either way.

positional arguments:
  SCRIPT                path to the script file

options:
  -h, --help            show this help message and exit
  --out FILE            sidecar file to create (must not exist)
  --model MODEL         OpenRouter model ID used to split the beats
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
```

## scenevoice keys

The per-user key file holds the provider keys so they need not live in a `.env` file in the folder you run from. On macOS and Linux it is usually `~/.config/scenevoice/keys.env`, or `$XDG_CONFIG_HOME/scenevoice/keys.env` when `XDG_CONFIG_HOME` is set; on Windows it is `%APPDATA%\scenevoice\keys.env`. `SCENEVOICE_KEYS_FILE` overrides the location. Values are read from standard input, never from the command line. A key need not end up in your shell history when you pipe it in from the clipboard (the `pbpaste` example below); typing the value inline with `printf` or `echo` would record it in history. For `ELEVENLABS_API_KEY`, enable the `text_to_speech` scope for synthesis (`synth`/`speak`), plus `voice_generation` and `voices_write` for hosted Voice Design (`voices design --provider elevenlabs`, `voices save-design`) and Instant Voice Cloning (`voices upload`, `voices unlink --delete-remote`, `voices remove --delete-remote`). The subcommands are below. A key is taken from the environment first, then the key file, then `./.env`.

Example:

```bash
scenevoice keys status
```

Options, copied from `--help`:

```text
usage: scenevoice keys [-h] {status,set,remove} ...

Manages the per-user key file. Values are read from standard input, never from the command line.

positional arguments:
  {status,set,remove}
    status             print which keys are saved in the key file as one JSON line
    set                save one key, reading its value from standard input
    remove             remove one key from the key file

options:
  -h, --help           show this help message and exit
```

### scenevoice keys status

Prints one JSON line saying which known keys the key file holds. It never prints a value, and it reports the key file only, not the environment.

Example:

```bash
scenevoice keys status
```

Options, copied from `--help`:

```text
usage: scenevoice keys status [-h]

Prints one JSON line saying which known keys the key file holds. Secret values are never printed.
It reports the key file only, not the environment.

options:
  -h, --help  show this help message and exit
```

### scenevoice keys set

Saves one key in the key file. Pipe the value in; do not type it as an argument. On a Mac, copy the key and run the example, which pipes the clipboard in. Nothing secret appears on the command line or in your shell history.

Example:

```bash
pbpaste | scenevoice keys set ELEVENLABS_API_KEY
```

Options, copied from `--help`:

```text
usage: scenevoice keys set [-h] NAME

Saves one key in the key file. The value is read from standard input, never from the command line,
for example: printf %s VALUE | scenevoice keys set NAME. One trailing newline is dropped.

positional arguments:
  NAME        one of: ELEVENLABS_API_KEY, OPENROUTER_API_KEY, DEEPGRAM_API_KEY

options:
  -h, --help  show this help message and exit
```

### scenevoice keys remove

Removes one key from the key file. It takes only the key name.

Example:

```bash
scenevoice keys remove ELEVENLABS_API_KEY
```

Options, copied from `--help`:

```text
usage: scenevoice keys remove [-h] NAME

Removes one key from the key file.

positional arguments:
  NAME        one of: ELEVENLABS_API_KEY, OPENROUTER_API_KEY, DEEPGRAM_API_KEY

options:
  -h, --help  show this help message and exit
```

## scenevoice tools

SceneVoice installs and downloads nothing: it connects to `scenevoice-local` or local HTTP servers you manage yourself. The settings are `SCENEVOICE_LOCAL_TTS_MODEL`, `SCENEVOICE_LOCAL_HTTP_URL`, `SCENEVOICE_LOCAL_HTTP_MODEL`, `SCENEVOICE_LOCAL_HTTP_ASR_URL`, `SCENEVOICE_LOCAL_HTTP_ASR_MODEL`, `SCENEVOICE_LOCAL_HTTP_DESIGN_URL`, and `SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL`. A setting is taken from the environment first, then from the per-user tools file; `./.env` is not read for them. The tools file is `tools.env`, usually in `~/.config/scenevoice/` (or `$XDG_CONFIG_HOME/scenevoice/`); `SCENEVOICE_TOOLS_FILE` names another one. The subcommands are below.

Example:

```bash
scenevoice tools status
```

Options, copied from `--help`:

```text
usage: scenevoice tools [-h] {status,check,set,remove} ...

Shows which local tools are available and stores their settings. SceneVoice installs and downloads
nothing.

positional arguments:
  {status,check,set,remove}
    status              print which tools are present and the saved settings as one JSON line
    check               run each tool once and print which are available as one JSON line
    set                 save one tool setting
    remove              remove one tool setting

options:
  -h, --help            show this help message and exit
```

### scenevoice tools status

Prints one JSON line. It only reads the configured settings; it runs no tool or network check.

Example:

```bash
scenevoice tools status
```

Options, copied from `--help`:

```text
usage: scenevoice tools status [-h]

Prints one JSON line saying which tools are present and what the settings are. It runs no tool.

options:
  -h, --help  show this help message and exit
```

### scenevoice tools check

Runs a short offline or loopback check on each configured tool, and prints one JSON line saying which are available and why not. The exit code is 0 whenever the report was made.

Example:

```bash
scenevoice tools check
```

Options, copied from `--help`:

```text
usage: scenevoice tools check [-h] [--tool {scenevoice-local,local-http,local-http-asr}]

Runs a short test with each tool that is present and prints one JSON line saying which are
available.

options:
  -h, --help            show this help message and exit
  --tool {scenevoice-local,local-http,local-http-asr}
                        check only this tool
```

### scenevoice tools set

Saves one setting in the per-user tools file. `SCENEVOICE_LOCAL_TTS_MODEL` is a local folder path for `--model local-custom`; `SCENEVOICE_LOCAL_HTTP_URL`, `SCENEVOICE_LOCAL_HTTP_ASR_URL`, and `SCENEVOICE_LOCAL_HTTP_DESIGN_URL` must be loopback `http://` URLs; `SCENEVOICE_LOCAL_HTTP_MODEL`, `SCENEVOICE_LOCAL_HTTP_ASR_MODEL`, and `SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL` are model names.

Example:

```bash
scenevoice tools set SCENEVOICE_LOCAL_HTTP_URL http://127.0.0.1:8000
```

Options, copied from `--help`:

```text
usage: scenevoice tools set [-h] NAME VALUE

Saves one setting in the per-user tools file. SCENEVOICE_LOCAL_TTS_MODEL is a local folder path
for --model local-custom; SCENEVOICE_LOCAL_HTTP_URL, SCENEVOICE_LOCAL_HTTP_ASR_URL, and
SCENEVOICE_LOCAL_HTTP_DESIGN_URL must be loopback http:// URLs; SCENEVOICE_LOCAL_HTTP_MODEL,
SCENEVOICE_LOCAL_HTTP_ASR_MODEL, and SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL are model names.

positional arguments:
  NAME        one of: SCENEVOICE_LOCAL_TTS_MODEL, SCENEVOICE_LOCAL_HTTP_URL,
              SCENEVOICE_LOCAL_HTTP_MODEL, SCENEVOICE_LOCAL_HTTP_ASR_URL,
              SCENEVOICE_LOCAL_HTTP_ASR_MODEL, SCENEVOICE_LOCAL_HTTP_DESIGN_URL,
              SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL
  VALUE       a local folder path (SCENEVOICE_LOCAL_TTS_MODEL), a loopback http:// URL
              (SCENEVOICE_LOCAL_HTTP_URL, SCENEVOICE_LOCAL_HTTP_ASR_URL,
              SCENEVOICE_LOCAL_HTTP_DESIGN_URL), or a model name (SCENEVOICE_LOCAL_HTTP_MODEL,
              SCENEVOICE_LOCAL_HTTP_ASR_MODEL, SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL)

options:
  -h, --help  show this help message and exit
```

### scenevoice tools remove

Removes one setting from the per-user tools file. A value in the environment still applies.

Example:

```bash
scenevoice tools remove SCENEVOICE_LOCAL_HTTP_URL
```

Options, copied from `--help`:

```text
usage: scenevoice tools remove [-h] NAME

Removes one setting from the per-user tools file.

positional arguments:
  NAME        one of: SCENEVOICE_LOCAL_TTS_MODEL, SCENEVOICE_LOCAL_HTTP_URL,
              SCENEVOICE_LOCAL_HTTP_MODEL, SCENEVOICE_LOCAL_HTTP_ASR_URL,
              SCENEVOICE_LOCAL_HTTP_ASR_MODEL, SCENEVOICE_LOCAL_HTTP_DESIGN_URL,
              SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL

options:
  -h, --help  show this help message and exit
```

## scenevoice voices

Stores normalized 24 kHz mono reference WAVs (1.5-30 seconds) and `voice.json` metadata (including optional ElevenLabs link metadata `"elevenlabs": {"voice_id", "ref_sha256"}`) for local and hosted voice cloning (`--voice custom:<slug>` with `--model local-pocket`, cloning `local-custom`, `local-http`, OpenRouter `fish-audio/s3-pro` and custom `author/slug` models, or linked ElevenLabs models). On macOS and Linux the library lives in `~/.config/scenevoice/voices/` (or `$XDG_CONFIG_HOME/scenevoice/voices/`); on Windows it is `%APPDATA%\scenevoice\voices\`. `SCENEVOICE_VOICES_DIR` overrides the location. `list`, `add`, `show`, local `remove`, and local `unlink` run locally with no keys and no network calls; `design` defaults to your configured loopback Local HTTP VoiceDesign server with no saved keys. Hosted ElevenLabs operations (`design --provider elevenlabs`, `save-design`, `upload`, `unlink --delete-remote`, and `remove --delete-remote`) make hosted calls using `ELEVENLABS_API_KEY` (requiring `voice_generation` and `voices_write` scopes alongside `text_to_speech` for synthesis). `voices remove`, `design`, `save-design`, `upload`, and `unlink` accept `--progress json`.

Example:

```bash
scenevoice voices list
```

Options, copied from `--help`:

```text
usage: scenevoice voices [-h] {list,add,show,remove,design,save-design,upload,unlink} ...

Manage reusable reference voices stored in your per-user voice library.

positional arguments:
  {list,add,show,remove,design,save-design,upload,unlink}
    list                list saved voices as JSON
    add                 add a reference WAV to the voice library
    show                print one voice record as JSON
    remove              remove a voice from the library
    design              generate a reference voice from a text prompt via local HTTP or ElevenLabs
                        VoiceDesign
    save-design         save a picked ElevenLabs Voice Design preview to the voice library
    upload              upload a local reference voice to ElevenLabs Instant Voice Cloning
    unlink              unlink a voice from its remote ElevenLabs voice ID

options:
  -h, --help            show this help message and exit
```

### scenevoice voices list

Prints all saved voice records in the per-user voice library as a JSON array on standard output (sorted by slug; `[]` when no voices are saved yet). Runs locally with no keys or network calls.

Example:

```bash
scenevoice voices list
```

Options, copied from `--help`:

```text
usage: scenevoice voices list [-h]

Print all saved voices as a JSON array on standard output.

options:
  -h, --help  show this help message and exit
```

### scenevoice voices add

Validates a reference WAV file (1.5-30 seconds), normalizes it to 24 kHz mono 16-bit WAV, saves it under `<voices_dir>/<slug>/` with metadata (`voice.json`), and prints the saved record as JSON. Slugs are 1-64 lowercase ASCII letters, digits, or internal hyphens. Optional metadata includes `--name`, `--transcript`, `--source` (`upload`, `record`, or `design`; default `upload`), and `--design-prompt`. Pass `--force` to overwrite an existing slug. Runs locally with no keys or network calls.

Example:

```bash
scenevoice voices add narrator ./sample.wav --name "Main Narrator" --transcript "Hello world."
```

Options, copied from `--help`:

```text
usage: scenevoice voices add [-h] [--name NAME] [--transcript TRANSCRIPT]
                             [--source {upload,record,design}] [--design-prompt DESIGN_PROMPT]
                             [--force]
                             slug wav_path

Validate, normalize to 24 kHz mono WAV, and save a reference voice. Prints the saved voice record
as JSON on standard output.

positional arguments:
  slug                  voice slug (1-64 lowercase ASCII letters, digits, or internal hyphens)
  wav_path              path to a reference WAV file (1.5-30 seconds)

options:
  -h, --help            show this help message and exit
  --name NAME           display name (defaults to SLUG)
  --transcript TRANSCRIPT
                        optional reference transcript text
  --source {upload,record,design}
                        voice provenance source (default: upload)
  --design-prompt DESIGN_PROMPT
                        optional voice design prompt metadata
  --force               overwrite an existing voice with the same slug
```

### scenevoice voices show

Prints the saved JSON record (slug, display name, transcript, SHA-256, duration, and timestamps) for one voice in the per-user voice library. Runs locally with no keys or network calls.

Example:

```bash
scenevoice voices show narrator
```

Options, copied from `--help`:

```text
usage: scenevoice voices show [-h] slug

Print metadata for one saved voice as JSON on standard output.

positional arguments:
  slug        voice slug to show

options:
  -h, --help  show this help message and exit
```

### scenevoice voices remove

Removes the saved voice directory and its reference audio from the per-user voice library. Packs already voiced with that slug keep their audio and recorded provenance in `synth_record.json`. Without `--delete-remote`, runs locally with no keys or network calls (any linked ElevenLabs voice remains in your ElevenLabs account). Pass `--delete-remote` to delete the linked remote ElevenLabs voice (`DELETE /v1/voices/{voice_id}`, requiring `ELEVENLABS_API_KEY` with `voices_write` scope) before removing the local directory.

Example:

```bash
scenevoice voices remove narrator
```

Options, copied from `--help`:

```text
usage: scenevoice voices remove [-h] [--delete-remote] [--progress {text,json}] slug

Delete a saved voice and its reference audio from the voice library.

positional arguments:
  slug                  voice slug to remove

options:
  -h, --help            show this help message and exit
  --delete-remote       also delete the linked remote ElevenLabs voice before removing locally
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
```

### scenevoice voices design

Synthesizes one or more reference clips from a voice description `--prompt` using either your configured loopback Local HTTP VoiceDesign server (`--provider local-http`, default) or hosted ElevenLabs Voice Design (`--provider elevenlabs`, using `ELEVENLABS_API_KEY` with `voice_generation` scope and `voices_write` when saving remotely). With `--provider local-http`, posts to `SCENEVOICE_LOCAL_HTTP_DESIGN_URL` (falling back to `SCENEVOICE_LOCAL_HTTP_URL`; model from `--model`, `SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL`, `SCENEVOICE_LOCAL_HTTP_MODEL`, or `tts-1`) with no saved keys and no direct hosted call; pass `SLUG` to save directly (`source: "design"`, optional `--name` and `--force`), or `--out FILE` to write a single normalized preview WAV. With `--provider elevenlabs`, makes a hosted call to ElevenLabs (uses provider quota; prompt 20-1000 characters; `--text` 100-1000 characters or auto-generated when omitted; default model `eleven_multilingual_ttv_v2`): pass `--out-dir DIR` to write all preview WAVs and `design.json` for review before running `voices save-design`, or pass `SLUG` to save preview 1 locally (add `--save-remote` to also create and link a permanent ElevenLabs voice).

Example:

```bash
# Local HTTP: design and save directly to the voice library
scenevoice voices design warm-narrator --prompt "warm, calm British narrator in their 30s"

# Local HTTP: design a preview WAV first, then save it with `voices add`
scenevoice voices design --prompt "warm, calm British narrator" --out preview.wav

# ElevenLabs: generate previews to a directory, then save one with `voices save-design`
scenevoice voices design --provider elevenlabs --prompt "A warm, calm British documentary narrator in their thirties" --out-dir ./previews
```

Options, copied from `--help`:

```text
usage: scenevoice voices design [-h] [--provider {local-http,elevenlabs}] --prompt PROMPT
                                [--text TEXT] [--out OUT] [--out-dir OUT_DIR] [--save-remote]
                                [--name NAME] [--model MODEL] [--force] [--progress {text,json}]
                                [slug]

Synthesize a reference voice from a voice description prompt using a loopback local HTTP
VoiceDesign server or ElevenLabs Voice Design.

positional arguments:
  slug                  voice slug to save in the voice library (omit when using --out or --out-
                        dir)

options:
  -h, --help            show this help message and exit
  --provider {local-http,elevenlabs}
                        Voice Design provider (default: local-http)
  --prompt PROMPT       voice description prompt for VoiceDesign
  --text TEXT           sample text to synthesize (defaults to built-in sentence for local-http,
                        auto-generated for elevenlabs)
  --out OUT             write a normalized preview WAV to FILE instead of saving to the voice
                        library (local-http only)
  --out-dir OUT_DIR     write preview WAVs and design.json manifest to DIR (elevenlabs only)
  --save-remote         also save preview 1 as a permanent ElevenLabs voice and link it
                        (elevenlabs + SLUG only)
  --name NAME           display name when saving to the voice library (defaults to SLUG)
  --model MODEL         override the VoiceDesign model
  --force               overwrite an existing voice with the same slug
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
```

### scenevoice voices save-design

Verifies the chosen preview WAV (`--pick N`, 1-based) against `design.json` in `DESIGN_DIR` (created by `scenevoice voices design --provider elevenlabs --out-dir DIR`), creates a permanent voice in your ElevenLabs account (`POST /v1/text-to-voice`, hosted call using `ELEVENLABS_API_KEY` with `voices_write` scope and a paid ElevenLabs plan), and saves the reference WAV locally under `SLUG` with its `"elevenlabs"` link metadata so `--voice custom:<slug>` works with ElevenLabs models as well as local/OpenRouter cloning. Pass `--force` to overwrite an existing unlinked local voice.

Example:

```bash
scenevoice voices save-design warm-narrator ./previews --pick 1
```

Options, copied from `--help`:

```text
usage: scenevoice voices save-design [-h] --pick PICK [--provider {elevenlabs}] [--name NAME]
                                     [--force] [--progress {text,json}]
                                     slug design_dir

Verify a preview WAV from a design directory, create the remote ElevenLabs voice, and save the
voice locally with its ElevenLabs link.

positional arguments:
  slug                  voice slug to save in the voice library
  design_dir            directory containing design.json and preview WAVs

options:
  -h, --help            show this help message and exit
  --pick PICK           1-based preview index from design.json to save
  --provider {elevenlabs}
                        remote provider (default: elevenlabs)
  --name NAME           display name when saving to the voice library (defaults to SLUG)
  --force               overwrite an existing unlinked voice with the same slug
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
```

### scenevoice voices upload

Uploads `reference.wav` for an existing local Voice Library entry `SLUG` to ElevenLabs Instant Voice Cloning (`POST /v1/voices/add`, hosted call using `ELEVENLABS_API_KEY` with `voices_write` scope; requires an ElevenLabs Starter+ plan) and records the returned `voice_id` and `ref_sha256` in `voice.json` so `--voice custom:<slug>` can be used with `eleven_flash_v2_5` and `eleven_v4`. Optional `--name` sets the remote voice display name and `--remove-background-noise` enables ElevenLabs noise removal.

Example:

```bash
scenevoice voices upload narrator --provider elevenlabs
```

Options, copied from `--help`:

```text
usage: scenevoice voices upload [-h] [--provider {elevenlabs}] [--name NAME]
                                [--remove-background-noise] [--progress {text,json}]
                                slug

Upload a saved local voice's reference.wav to ElevenLabs IVC and link the remote voice ID.

positional arguments:
  slug                  voice slug to upload

options:
  -h, --help            show this help message and exit
  --provider {elevenlabs}
                        remote provider (default: elevenlabs)
  --name NAME           remote voice display name (defaults to the saved voice's name)
  --remove-background-noise
                        enable ElevenLabs background noise removal during IVC upload
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
```

### scenevoice voices unlink

Clears the `"elevenlabs"` link metadata from `voice.json` for `SLUG` while keeping the local reference audio in your Voice Library. Without `--delete-remote`, runs locally with no keys or network calls and leaves the voice in your ElevenLabs account. Pass `--delete-remote` to delete the remote ElevenLabs voice (`DELETE /v1/voices/{voice_id}`, hosted call using `ELEVENLABS_API_KEY` with `voices_write` scope) before clearing the local link.

Example:

```bash
scenevoice voices unlink narrator --provider elevenlabs
```

Options, copied from `--help`:

```text
usage: scenevoice voices unlink [-h] [--provider {elevenlabs}] [--delete-remote]
                                [--progress {text,json}]
                                slug

Remove the ElevenLabs voice link from voice.json, optionally deleting the remote voice first.

positional arguments:
  slug                  voice slug to unlink

options:
  -h, --help            show this help message and exit
  --provider {elevenlabs}
                        remote provider (default: elevenlabs)
  --delete-remote       delete the remote ElevenLabs voice before clearing the local link
  --progress {text,json}
                        progress format: text (default) or json (JSON lines on stderr)
```

## scenevoice web

Starts a local web page for the same steps and opens it in your browser. It listens on `127.0.0.1` only, so only this computer can reach it, and the link carries a secret token for that launch. Keep the window open while you work and press Control-C to stop. The page can run the hosted steps for you, so it can use provider quota after you confirm. It uses only the key file for keys (see `scenevoice keys`), not environment variables or `./.env`.

Example:

```bash
scenevoice web
```

Options, copied from `--help`:

```text
usage: scenevoice web [-h] [--port N] [--no-open]

Starts SceneVoice's local web page on this computer and opens it in your browser. Keep the window
open while you work; press Control-C to stop. Only this computer can reach it.

options:
  -h, --help  show this help message and exit
  --port N    port to listen on, 1024 to 65535 (default 47615); the same port keeps old browser
              tabs useful
  --no-open   print the link but do not open the browser
```

## scenevoice mcp

Starts a local-only Model Context Protocol (MCP) server over standard input and output (pure JSON-RPC on stdout; diagnostics on stderr only; no HTTP/SSE listener). All file reads, writes, and CLI paths are confined to `--workspace` (or `SCENEVOICE_WORKSPACE`, or the default SceneVoice workspace folder) via a workspace-anchored directory handle, rejecting symlinks, hard links, FIFOs, and any overlap with the key or tools file. Subcommands run as isolated CLI subprocesses using only the per-user key file (never environment variables or `./.env`). `keys_status`, `tools_status`, and `tools_check` are strictly read-only (secret and tool-config mutation are not exposed). Local and free operations run in one step; hosted paid calls (`synth`, `speak`, `align`, `beats`, and hosted `voices` operations) are gated by MCP elicitation when the client supports it, or a single-use 5-minute `confirm_token` bound to canonical arguments and input SHA-256 with under-lock `--dry-run` scope re-verification before spending quota.

Example:

```bash
scenevoice mcp --workspace /path/to/workspace
```

Options, copied from `--help`:

```text
usage: scenevoice mcp [-h] [--workspace DIR]

Starts SceneVoice's local MCP server over standard input and output for MCP clients on this
computer. Uses --workspace, SCENEVOICE_WORKSPACE, or the default SceneVoice workspace folder.

options:
  -h, --help       show this help message and exit
  --workspace DIR  absolute path to the workspace folder (overrides SCENEVOICE_WORKSPACE)
```
