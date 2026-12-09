<!-- Wording approved by the owner 2026-11-25; the WS50 slice B additions approved by the owner 2026-11-25 (after review); WS60 BYOLI wording approved by the owner 2026-12-04. -->
# Install SceneVoice on Mac, Linux or Windows (experimental)

This page is for people who do not write code. You will paste a few lines into a terminal. You do this once.

## Before you start

- You need a Mac (tested on Apple Silicon), a Linux computer, or a Windows computer (Windows support is **experimental**), and an internet connection.
- On a Mac, open the Terminal app (in Applications, in the Utilities folder). On Linux, open your terminal app. On Windows, open PowerShell (or Windows Terminal).
- You do not need to install Python, Node or ffmpeg yourself.

## Step 1: Install uv (once)

uv is a small helper program that installs SceneVoice and the right version of Python for it. Open a terminal, paste this line and press Enter:

On Mac or Linux:

<!-- Owner approved this exact uv installer line on 2026-11-25. Agents never run it. -->
```
curl -LsSf https://astral.sh/uv/install.sh | sh
```

On Windows (PowerShell):

```powershell
irm https://astral.sh/uv/install.ps1 | iex
```

When it finishes, close the terminal (or PowerShell) and open it again.

## Step 2: Install SceneVoice (once)

<!-- UNVERIFIED: the v0.5.0 release URL on this page does not exist until version 0.5.0 is published. -->
Paste this line and press Enter:

```
uv tool install --python 3.12 https://github.com/dtbndr/open-scene-voice/releases/download/v0.5.0/scenevoice-0.5.0-py3-none-any.whl
```

The line says `--python 3.12` because SceneVoice has only been tested with Python 3.12, and without it uv would pick the newest Python it finds.

## Step 3: Let your terminal find SceneVoice (once)

Paste this line and press Enter:

```
uv tool update-shell
```

This updates your shell configuration (`~/.zshenv` on macOS, your shell profile such as `~/.bashrc` or `~/.profile` on Linux, or your user `PATH` on Windows) so that your terminal knows where SceneVoice lives. If the installer in Step 1 already set this up, the line only says that the folder is already on your path, and nothing changes. Either way, close the terminal (or PowerShell) and open a new window. The new window is needed: the old one does not see the change.

## Step 4: Start SceneVoice

In a terminal, type this and press Enter:

```
scenevoice web
```

The terminal prints "SceneVoice is running." and then a line starting "Open it here:" followed by a link. Your browser opens on SceneVoice. If it does not, click or copy that link into your browser. The link is private to this run: a new run prints a new link.

**Keep the terminal window open while you work.** Closing it stops SceneVoice.

On macOS, the first time you run SceneVoice it may ask whether Terminal can access your Documents folder. Choose Allow, or SceneVoice cannot save your work.

## If SceneVoice stops

If you closed the terminal window, the SceneVoice page in your browser says:

> SceneVoice has stopped.
> The terminal window was probably closed. Your work is saved in the SceneVoice folder in your Documents folder.
> To carry on: open a terminal, type scenevoice web and press Enter.

The page has a "Copy the command" button that copies `scenevoice web` so you can paste it into a terminal.

Your scripts are not lost. Start SceneVoice again with `scenevoice web` and open the new link it prints.

## Optional: voice and line timings on this computer

SceneVoice does not install or download local voice or alignment tools. If you install them yourself, SceneVoice detects them and shows them as available (run `scenevoice tools status` or `scenevoice tools check`, or open **Local tools** in the web app):

- **`whisper-cli`** (whisper.cpp) with `SCENEVOICE_WHISPER_MODEL` for local line timing (`scenevoice align --aligner local`, or on the Review screen). Only English with `base.en` has been measured; non-English Whisper alignment is experimental.
- **`piper`** with `SCENEVOICE_PIPER_VOICES_DIR` holding English `.onnx` and `.onnx.json` voice pairs (`--model piper`).
- **Hugging Face TTS (`--model hf-tts`) via the companion wrapper (`scenevoice-hf-tts`)**: if you already have a Python 3.10+ ML environment (`mlx-audio`, `qwen-tts`, `kokoro`, or `transformers`) with a cached Hugging Face TTS model on disk, install the zero-dependency companion wheel (`scenevoice_hf_tts-<version>-py3-none-any.whl`) from the GitHub Releases page or a local wheel path into that existing environment, make sure `scenevoice-hf-tts` is on your `PATH`, and set `SCENEVOICE_HF_TTS_MODEL` to your local model folder, `org/name` repo ID, or `https://huggingface.co/org/name` URL:

  ```
  pip install /path/to/scenevoice_hf_tts-<version>-py3-none-any.whl
  scenevoice tools set SCENEVOICE_HF_TTS_MODEL <repo-id-or-local-path>
  scenevoice tools check --tool scenevoice-hf-tts
  ```

  `scenevoice tools check` runs `scenevoice-hf-tts --check --model <ref>` strictly offline (no weights are downloaded or loaded) to verify the cached model and discover its pre-built speaker names. For **Kokoro**: PyTorch `hexgrad/Kokoro-82M` uses the `kokoro` package with `en_core_web_sm` installed in that environment (loaded under a narrow `weights_only=True` boundary allowing only a single root `.pth` and `voices/<stem>.pt` files; all other models require `.safetensors` weights only); MLX Kokoro snapshots on Apple Silicon (e.g. `mlx-community/Kokoro-82M-bf16`) use `mlx-audio` with `misaki` and `en_core_web_sm` (for English voices) in that environment. During `scenevoice synth --model hf-tts` (2500-character scene cap, optional `--instruction`), SceneVoice launches `scenevoice-hf-tts` on demand over `127.0.0.1` (`trust_remote_code=False`, offline only) and stops it automatically when voicing finishes.
- **Local HTTP TTS server** (`--model local-http`) via `SCENEVOICE_LOCAL_HTTP_URL` (loopback `http://` URL serving `POST /v1/audio/speech` returning WAV) and optional `SCENEVOICE_LOCAL_HTTP_MODEL` (default `tts-1`; servers requiring a specific model name or repo ID, such as `mlx_audio.server`, need `SCENEVOICE_LOCAL_HTTP_MODEL` set). SceneVoice sends OpenAI's `instructions` field, so servers expecting a different field name (such as `mlx_audio.server`'s `instruct`) ignore `--instruction`. SceneVoice installs and downloads nothing and sends no saved keys; `tools check` proves HTTP reachability only, and you verify what your server runs and whether it incurs charges. See the [CLI reference](cli.md) for all options.

## Next

Add your voice-provider keys inside SceneVoice, then follow the screens. The script rules are in the [script guide](script-format.md). What changed in each release is in the [release notes](release-notes.md).
