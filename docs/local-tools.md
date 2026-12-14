<!-- Generated from ui/src/lib/tool-recipes.json by .venv/bin/python scripts/make_local_tools_doc.py. Do not edit by hand. -->
# Local voice and line-timing setup (optional)

SceneVoice does not install tools itself. Run a setup command in your terminal, then verify with `scenevoice tools check` or click **Check again** on the **Local tools** page in `scenevoice web`.

## Local starter (scenevoice-local)

Offline voices and Whisper base.en line timing on this computer. Run one setup command in your terminal, then click Check again.

> Setup downloads the voice pack and Whisper base.en once. After setup, SceneVoice runs voices and line timing offline on this computer with no API keys.

### Kokoro (recommended)

Natural English voices (11 speakers) plus Whisper base.en line timing. Best starting point for most scripts.

#### macOS (Apple Silicon)

1. Open Terminal, paste this command, and press Enter:

   ```bash
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl && scenevoice-local setup --voice-pack kokoro
   ```

2. Verify in SceneVoice:

   ```bash
   scenevoice tools check --tool scenevoice-local
   ```

#### macOS (Intel)

1. Open Terminal, paste this command, and press Enter:

   ```bash
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl && scenevoice-local setup --voice-pack kokoro
   ```

2. Verify in SceneVoice:

   ```bash
   scenevoice tools check --tool scenevoice-local
   ```

#### Linux

1. Open your terminal, paste this command, and press Enter:

   ```bash
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl && scenevoice-local setup --voice-pack kokoro
   ```

2. Verify in SceneVoice:

   ```bash
   scenevoice tools check --tool scenevoice-local
   ```

#### Windows

1. Open PowerShell, paste this command, and press Enter:

   ```powershell
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl; if ($?) { scenevoice-local setup --voice-pack kokoro }
   ```

2. Verify in SceneVoice:

   ```powershell
   scenevoice tools check --tool scenevoice-local
   ```

### Kitten (lightweight)

Smaller, faster English voice pack (8 speakers) plus Whisper base.en line timing. Good for slower machines or smaller downloads.

#### macOS (Apple Silicon)

1. Open Terminal, paste this command, and press Enter:

   ```bash
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl && scenevoice-local setup --voice-pack kitten
   ```

2. Verify in SceneVoice:

   ```bash
   scenevoice tools check --tool scenevoice-local
   ```

#### macOS (Intel)

1. Open Terminal, paste this command, and press Enter:

   ```bash
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl && scenevoice-local setup --voice-pack kitten
   ```

2. Verify in SceneVoice:

   ```bash
   scenevoice tools check --tool scenevoice-local
   ```

#### Linux

1. Open your terminal, paste this command, and press Enter:

   ```bash
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl && scenevoice-local setup --voice-pack kitten
   ```

2. Verify in SceneVoice:

   ```bash
   scenevoice tools check --tool scenevoice-local
   ```

#### Windows

1. Open PowerShell, paste this command, and press Enter:

   ```powershell
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl; if ($?) { scenevoice-local setup --voice-pack kitten }
   ```

2. Verify in SceneVoice:

   ```powershell
   scenevoice tools check --tool scenevoice-local
   ```

### Piper (extra languages)

Compact English starter voice (1 speaker) plus Whisper base.en line timing. Pair with extra-language Piper ONNX folders via SCENEVOICE_LOCAL_TTS_MODEL.

#### macOS (Apple Silicon)

1. Open Terminal, paste this command, and press Enter:

   ```bash
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl && scenevoice-local setup --voice-pack piper
   ```

2. Verify in SceneVoice:

   ```bash
   scenevoice tools check --tool scenevoice-local
   ```

#### macOS (Intel)

1. Open Terminal, paste this command, and press Enter:

   ```bash
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl && scenevoice-local setup --voice-pack piper
   ```

2. Verify in SceneVoice:

   ```bash
   scenevoice tools check --tool scenevoice-local
   ```

#### Linux

1. Open your terminal, paste this command, and press Enter:

   ```bash
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl && scenevoice-local setup --voice-pack piper
   ```

2. Verify in SceneVoice:

   ```bash
   scenevoice tools check --tool scenevoice-local
   ```

#### Windows

1. Open PowerShell, paste this command, and press Enter:

   ```powershell
   uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl; if ($?) { scenevoice-local setup --voice-pack piper }
   ```

2. Verify in SceneVoice:

   ```powershell
   scenevoice tools check --tool scenevoice-local
   ```

You can install more than one voice pack by running the setup command again with another pack. To use your own sherpa-onnx voice folder, set SCENEVOICE_LOCAL_TTS_MODEL.

## Advanced: Local HTTP server (external TTS / ASR)

Use this only if you already run your own OpenAI-compatible local speech or transcription server on `127.0.0.1` instead of `scenevoice-local`.

### Local HTTP voices (local-http)

Connects to your own OpenAI-compatible speech server on this computer (POST /v1/audio/speech returning WAV on 127.0.0.1).

> SceneVoice sends no saved API keys and posts script text only to your loopback URL. You verify what your server runs and whether it incurs charges; tools check verifies HTTP reachability only.

#### macOS (Apple Silicon)

1. Start your own local speech server on 127.0.0.1 (for example mlx_audio.server, Kokoro-FastAPI, or Speaches).

2. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_URL http://127.0.0.1:8000
   scenevoice tools check --tool local-http
   ```

#### macOS (Intel)

1. Start your own local speech server on 127.0.0.1 (for example Kokoro-FastAPI or Speaches).

2. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_URL http://127.0.0.1:8000
   scenevoice tools check --tool local-http
   ```

#### Linux

1. Start your own local speech server on 127.0.0.1 (for example Kokoro-FastAPI or Speaches).

2. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_URL http://127.0.0.1:8000
   scenevoice tools check --tool local-http
   ```

#### Windows

1. Start your own local speech server on 127.0.0.1 (for example Kokoro-FastAPI or Speaches).

2. Point SceneVoice at it and verify:

   ```powershell
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_URL http://127.0.0.1:8000
   scenevoice tools check --tool local-http
   ```

If your server requires a specific model name or repo ID (for example mlx_audio.server), also set SCENEVOICE_LOCAL_HTTP_MODEL (default: tts-1). If the same server also serves POST /v1/audio/transcriptions, local-http-asr reuses SCENEVOICE_LOCAL_HTTP_URL automatically.

### Local HTTP line timing (local-http-asr)

Connects to your own OpenAI-compatible transcription server on this computer (POST /v1/audio/transcriptions returning word timestamps on 127.0.0.1).

> SceneVoice sends no saved API keys and posts scene audio only to your loopback URL (POST /v1/audio/transcriptions). You verify what your server runs and whether it incurs charges; tools check verifies HTTP reachability only.

#### macOS (Apple Silicon)

1. Start your own local transcription server on 127.0.0.1 (for example Speaches, mlx_audio.server, llama-server, or vLLM-Omni), or reuse a server already running at SCENEVOICE_LOCAL_HTTP_URL.

2. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_ASR_URL http://127.0.0.1:8001
   scenevoice tools check --tool local-http-asr
   ```

#### macOS (Intel)

1. Start your own local transcription server on 127.0.0.1 (for example Speaches, llama-server, or vLLM-Omni), or reuse a server already running at SCENEVOICE_LOCAL_HTTP_URL.

2. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_ASR_URL http://127.0.0.1:8001
   scenevoice tools check --tool local-http-asr
   ```

#### Linux

1. Start your own local transcription server on 127.0.0.1 (for example Speaches, llama-server, or vLLM-Omni), or reuse a server already running at SCENEVOICE_LOCAL_HTTP_URL.

2. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_ASR_URL http://127.0.0.1:8001
   scenevoice tools check --tool local-http-asr
   ```

#### Windows

1. Start your own local transcription server on 127.0.0.1 (for example Speaches, llama-server, or vLLM-Omni), or reuse a server already running at SCENEVOICE_LOCAL_HTTP_URL.

2. Point SceneVoice at it and verify:

   ```powershell
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_ASR_URL http://127.0.0.1:8001
   scenevoice tools check --tool local-http-asr
   ```

SCENEVOICE_LOCAL_HTTP_ASR_URL is optional: when unset, SceneVoice reuses SCENEVOICE_LOCAL_HTTP_URL. If your server requires a specific ASR model name or repo ID, also set SCENEVOICE_LOCAL_HTTP_ASR_MODEL (default: whisper-1).

## Uninstall

To uninstall `scenevoice-local` and remove cached models or settings, see [Uninstall in `docs/install.md`](install.md#uninstall).
