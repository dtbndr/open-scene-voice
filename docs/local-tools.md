<!-- Generated from ui/src/lib/tool-recipes.json by .venv/bin/python scripts/make_local_tools_doc.py. Do not edit by hand. -->
# Local voice and line-timing setup (optional)

SceneVoice does not install or download local voice or alignment tools. If you want free voices or line timing on your own computer, follow a starter recipe below for your OS, then verify with `scenevoice tools check` or the **Local tools** page in `scenevoice web`.

These recipes reuse `uv` (and `uvx`) from the [install guide](install.md). You do not need to manage Python virtual environments by hand.

## Line timing (whisper-cli)

Finds line start times on your computer with no key and no network call. Used by default for local voices and optionally for hosted voices.

> Only English with base.en has been measured; non-English Whisper alignment is experimental.

### macOS (Apple Silicon)

1. Install whisper-cpp with Homebrew (requires Homebrew on your Mac):

   ```bash
   brew install whisper-cpp
   ```

2. Download the base.en model (~142 MB):

   ```bash
   mkdir -p ~/.local/share/scenevoice/models && curl -fL -o ~/.local/share/scenevoice/models/ggml-base.en.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_WHISPER_MODEL "$HOME/.local/share/scenevoice/models/ggml-base.en.bin"
   scenevoice tools check --tool whisper-cli
   ```

### macOS (Intel)

1. Install whisper-cpp with Homebrew (requires Homebrew on your Mac):

   ```bash
   brew install whisper-cpp
   ```

2. Download the base.en model (~142 MB):

   ```bash
   mkdir -p ~/.local/share/scenevoice/models && curl -fL -o ~/.local/share/scenevoice/models/ggml-base.en.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_WHISPER_MODEL "$HOME/.local/share/scenevoice/models/ggml-base.en.bin"
   scenevoice tools check --tool whisper-cli
   ```

### Linux

1. Install whisper-cli from your distro package manager, or build ggml-org/whisper.cpp (cmake -B build && cmake --build build --config Release) and place whisper-cli on your PATH.

2. Download the base.en model (~142 MB):

   ```bash
   mkdir -p ~/.local/share/scenevoice/models && curl -fL -o ~/.local/share/scenevoice/models/ggml-base.en.bin https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_WHISPER_MODEL "$HOME/.local/share/scenevoice/models/ggml-base.en.bin"
   scenevoice tools check --tool whisper-cli
   ```

### Windows

1. Download whisper-bin-x64.zip from github.com/ggml-org/whisper.cpp/releases, unzip it (for example to C:\whisper), add that folder to your user PATH, and install the Microsoft Visual C++ Redistributable if prompted. Open a new PowerShell window after editing PATH.

2. Download the base.en model (~142 MB) in PowerShell:

   ```powershell
   New-Item -ItemType Directory -Force "$HOME\scenevoice-models" | Out-Null; Invoke-WebRequest -Uri "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base.en.bin" -OutFile "$HOME\scenevoice-models\ggml-base.en.bin"
   ```

3. Point SceneVoice at it and verify:

   ```powershell
   scenevoice tools set SCENEVOICE_WHISPER_MODEL "$HOME\scenevoice-models\ggml-base.en.bin"
   scenevoice tools check --tool whisper-cli
   ```

## Piper voices (piper)

Fast, lightweight CPU-only English voices (~63 MB per voice) with no key and no hosted call.

> Keep the Piper voices folder path short: Piper can fail on very long paths.

### macOS (Apple Silicon)

1. Install piper onto your PATH using uv:

   ```bash
   uv tool install --python 3.12 piper-tts
   ```

2. Download a starter English voice (en_US-lessac-medium, ~63 MB):

   ```bash
   mkdir -p ~/.local/share/scenevoice/piper-voices && uvx --python 3.12 --from piper-tts python -m piper.download_voices --download-dir ~/.local/share/scenevoice/piper-voices en_US-lessac-medium
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_PIPER_VOICES_DIR "$HOME/.local/share/scenevoice/piper-voices"
   scenevoice tools check --tool piper
   ```

### macOS (Intel)

1. Install piper onto your PATH using uv:

   ```bash
   uv tool install --python 3.12 piper-tts
   ```

2. Download a starter English voice (en_US-lessac-medium, ~63 MB):

   ```bash
   mkdir -p ~/.local/share/scenevoice/piper-voices && uvx --python 3.12 --from piper-tts python -m piper.download_voices --download-dir ~/.local/share/scenevoice/piper-voices en_US-lessac-medium
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_PIPER_VOICES_DIR "$HOME/.local/share/scenevoice/piper-voices"
   scenevoice tools check --tool piper
   ```

### Linux

1. Install piper onto your PATH using uv:

   ```bash
   uv tool install --python 3.12 piper-tts
   ```

2. Download a starter English voice (en_US-lessac-medium, ~63 MB):

   ```bash
   mkdir -p ~/.local/share/scenevoice/piper-voices && uvx --python 3.12 --from piper-tts python -m piper.download_voices --download-dir ~/.local/share/scenevoice/piper-voices en_US-lessac-medium
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_PIPER_VOICES_DIR "$HOME/.local/share/scenevoice/piper-voices"
   scenevoice tools check --tool piper
   ```

### Windows

1. Install piper onto your PATH using uv in PowerShell:

   ```powershell
   uv tool install --python 3.12 piper-tts
   ```

2. Download a starter English voice (en_US-lessac-medium, ~63 MB):

   ```powershell
   New-Item -ItemType Directory -Force "$HOME\piper-voices" | Out-Null; uvx --python 3.12 --from piper-tts python -m piper.download_voices --download-dir "$HOME\piper-voices" en_US-lessac-medium
   ```

3. Point SceneVoice at it and verify:

   ```powershell
   scenevoice tools set SCENEVOICE_PIPER_VOICES_DIR "$HOME\piper-voices"
   scenevoice tools check --tool piper
   ```

## Local HTTP voices (local-http)

Connects to your own OpenAI-compatible speech server on this computer (POST /v1/audio/speech returning WAV on 127.0.0.1).

> SceneVoice sends no saved API keys and posts script text only to your loopback URL. You verify what your server runs and whether it incurs charges; tools check verifies HTTP reachability only.

### macOS (Apple Silicon)

1. Start your own local speech server on 127.0.0.1 (for example mlx_audio.server, Kokoro-FastAPI, or Speaches).

2. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_URL http://127.0.0.1:8000
   scenevoice tools check --tool local-http
   ```

### macOS (Intel)

1. Start your own local speech server on 127.0.0.1 (for example Kokoro-FastAPI or Speaches).

2. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_URL http://127.0.0.1:8000
   scenevoice tools check --tool local-http
   ```

### Linux

1. Start your own local speech server on 127.0.0.1 (for example Kokoro-FastAPI or Speaches).

2. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_URL http://127.0.0.1:8000
   scenevoice tools check --tool local-http
   ```

### Windows

1. Start your own local speech server on 127.0.0.1 (for example Kokoro-FastAPI or Speaches).

2. Point SceneVoice at it and verify:

   ```powershell
   scenevoice tools set SCENEVOICE_LOCAL_HTTP_URL http://127.0.0.1:8000
   scenevoice tools check --tool local-http
   ```

If your server requires a specific model name or repo ID (for example mlx_audio.server), also set SCENEVOICE_LOCAL_HTTP_MODEL (default: tts-1).

## Hugging Face TTS (scenevoice-hf-tts)

Runs cached Hugging Face TTS models strictly offline on demand via the zero-dependency scenevoice-hf-tts companion wrapper.

### Kokoro-82M (fast starter)

Recommended starter: fast, lightweight, English and multilingual voices.

#### macOS (Apple Silicon)

1. Install scenevoice-hf-tts with the Apple Silicon MLX runtime onto your PATH (this one install covers both Kokoro-82M and Qwen3-TTS on Apple Silicon):

   ```bash
   uv tool install --python 3.12 --with mlx-audio --with "misaki[en]" --with "en-core-web-sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl" https://github.com/dtbndr/open-scene-voice/releases/download/v0.5.1/scenevoice_hf_tts-0.5.1-py3-none-any.whl
   ```

2. Download the Kokoro-82M MLX snapshot into your local Hugging Face cache:

   ```bash
   uvx --from huggingface_hub hf download mlx-community/Kokoro-82M-bf16
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_HF_TTS_MODEL mlx-community/Kokoro-82M-bf16
   scenevoice tools check --tool scenevoice-hf-tts
   ```

#### macOS (Intel)

1. Install scenevoice-hf-tts with the PyTorch Kokoro runtime onto your PATH (install espeak-ng via Homebrew if Kokoro asks for it):

   ```bash
   uv tool install --python 3.12 --with kokoro --with "en-core-web-sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl" https://github.com/dtbndr/open-scene-voice/releases/download/v0.5.1/scenevoice_hf_tts-0.5.1-py3-none-any.whl
   ```

2. Download the Kokoro-82M snapshot into your local Hugging Face cache:

   ```bash
   uvx --from huggingface_hub hf download hexgrad/Kokoro-82M
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_HF_TTS_MODEL hexgrad/Kokoro-82M
   scenevoice tools check --tool scenevoice-hf-tts
   ```

#### Linux

1. Install scenevoice-hf-tts with the PyTorch Kokoro runtime onto your PATH (install espeak-ng from your distro package manager if Kokoro asks for it):

   ```bash
   uv tool install --python 3.12 --with kokoro --with "en-core-web-sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl" https://github.com/dtbndr/open-scene-voice/releases/download/v0.5.1/scenevoice_hf_tts-0.5.1-py3-none-any.whl
   ```

2. Download the Kokoro-82M snapshot into your local Hugging Face cache:

   ```bash
   uvx --from huggingface_hub hf download hexgrad/Kokoro-82M
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_HF_TTS_MODEL hexgrad/Kokoro-82M
   scenevoice tools check --tool scenevoice-hf-tts
   ```

#### Windows

1. Install scenevoice-hf-tts with the PyTorch Kokoro runtime onto your PATH in PowerShell:

   ```powershell
   uv tool install --python 3.12 --with kokoro --with "en-core-web-sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl" https://github.com/dtbndr/open-scene-voice/releases/download/v0.5.1/scenevoice_hf_tts-0.5.1-py3-none-any.whl
   ```

2. Download the Kokoro-82M snapshot into your local Hugging Face cache:

   ```powershell
   uvx --from huggingface_hub hf download hexgrad/Kokoro-82M
   ```

3. Point SceneVoice at it and verify:

   ```powershell
   scenevoice tools set SCENEVOICE_HF_TTS_MODEL hexgrad/Kokoro-82M
   scenevoice tools check --tool scenevoice-hf-tts
   ```

### Qwen3-TTS CustomVoice 1.7B

Expressive 9-speaker model with optional style instructions (~3.5 GB download).

#### macOS (Apple Silicon)

1. If you already installed the Kokoro-82M MLX runtime above, skip straight to step 2. Otherwise install scenevoice-hf-tts with mlx-audio onto your PATH:

   ```bash
   uv tool install --python 3.12 --with mlx-audio https://github.com/dtbndr/open-scene-voice/releases/download/v0.5.1/scenevoice_hf_tts-0.5.1-py3-none-any.whl
   ```

2. Download Qwen3-TTS CustomVoice 1.7B (~3.5 GB; ~16 GB RAM recommended for long scenes):

   ```bash
   uvx --from huggingface_hub hf download mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-bf16
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_HF_TTS_MODEL mlx-community/Qwen3-TTS-12Hz-1.7B-CustomVoice-bf16
   scenevoice tools check --tool scenevoice-hf-tts
   ```

#### macOS (Intel)

1. Install scenevoice-hf-tts with the qwen-tts runtime onto your PATH (--force replaces an earlier scenevoice-hf-tts runtime):

   ```bash
   uv tool install --force --python 3.12 --with qwen-tts https://github.com/dtbndr/open-scene-voice/releases/download/v0.5.1/scenevoice_hf_tts-0.5.1-py3-none-any.whl
   ```

2. Download Qwen3-TTS CustomVoice 1.7B (heavy on CPU; a GPU is strongly recommended):

   ```bash
   uvx --from huggingface_hub hf download Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_HF_TTS_MODEL Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice
   scenevoice tools check --tool scenevoice-hf-tts
   ```

#### Linux

1. Install scenevoice-hf-tts with the qwen-tts runtime onto your PATH (--force replaces an earlier scenevoice-hf-tts runtime):

   ```bash
   uv tool install --force --python 3.12 --with qwen-tts https://github.com/dtbndr/open-scene-voice/releases/download/v0.5.1/scenevoice_hf_tts-0.5.1-py3-none-any.whl
   ```

2. Download Qwen3-TTS CustomVoice 1.7B (heavy on CPU; a GPU is strongly recommended):

   ```bash
   uvx --from huggingface_hub hf download Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice
   ```

3. Point SceneVoice at it and verify:

   ```bash
   scenevoice tools set SCENEVOICE_HF_TTS_MODEL Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice
   scenevoice tools check --tool scenevoice-hf-tts
   ```

#### Windows

1. Install scenevoice-hf-tts with the qwen-tts runtime onto your PATH in PowerShell (--force replaces an earlier scenevoice-hf-tts runtime):

   ```powershell
   uv tool install --force --python 3.12 --with qwen-tts https://github.com/dtbndr/open-scene-voice/releases/download/v0.5.1/scenevoice_hf_tts-0.5.1-py3-none-any.whl
   ```

2. Download Qwen3-TTS CustomVoice 1.7B (heavy on CPU; a GPU is strongly recommended):

   ```powershell
   uvx --from huggingface_hub hf download Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice
   ```

3. Point SceneVoice at it and verify:

   ```powershell
   scenevoice tools set SCENEVOICE_HF_TTS_MODEL Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice
   scenevoice tools check --tool scenevoice-hf-tts
   ```

Already have a Python 3.10+ ML environment (mlx-audio, qwen-tts, kokoro, or transformers) or another Hugging Face TTS model? Install scenevoice_hf_tts-0.5.1-py3-none-any.whl into that environment, make sure scenevoice-hf-tts is on your PATH, cache your model, and set SCENEVOICE_HF_TTS_MODEL to its repo ID, Hugging Face URL, or local folder.
