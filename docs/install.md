# Install SceneVoice on Mac, Linux or Windows (experimental)

This page is for people who do not write code. You will paste a few lines into a terminal. You do this once.

## Before you start

- You need a Mac (tested on Apple Silicon), a Linux computer, or a Windows computer (Windows support is **experimental**), and an internet connection.
- On a Mac, open the Terminal app (in Applications, in the Utilities folder). On Linux, open your terminal app. On Windows, open PowerShell (or Windows Terminal).
- You do not need to install Python, Node or ffmpeg yourself.

## Step 1: Install uv (once)

uv is a small helper program that installs SceneVoice and the right version of Python for it. Open a terminal, paste this line and press Enter:

On Mac or Linux:

```
curl -LsSf https://astral.sh/uv/install.sh | sh
```

On Windows (PowerShell):

```powershell
irm https://astral.sh/uv/install.ps1 | iex
```

When it finishes, close the terminal (or PowerShell) and open it again.

## Step 2: Install SceneVoice (once)

Paste this line and press Enter:

```
uv tool install --python 3.12 scenevoice
```

The line says `--python 3.12` because SceneVoice has only been tested with Python 3.12, and without it uv would pick the newest Python it finds. Direct wheel downloads (`scenevoice-0.10.1-py3-none-any.whl`) are also published on [GitHub Releases](https://github.com/dtbndr/open-scene-voice/releases).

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

## Optional: voice and line timing on this computer

SceneVoice itself installs no ML packages and downloads no models (each release publishes two separate packages on PyPI and [GitHub Releases](https://github.com/dtbndr/open-scene-voice/releases): `scenevoice` / `scenevoice-0.10.1-py3-none-any.whl` for SceneVoice, and the optional companion `scenevoice-local` / `scenevoice_local-0.10.1-py3-none-any.whl`). If you want offline voices and line timing on this computer with no API keys, install the local starter companion in one paste:

On Mac or Linux:

```bash
uv tool install --python 3.12 scenevoice-local && scenevoice-local setup --voice-pack kokoro
```

On Windows (PowerShell):

```powershell
uv tool install --python 3.12 scenevoice-local; if ($?) { scenevoice-local setup --voice-pack kokoro }
```

Once installed, SceneVoice detects `scenevoice-local` automatically (run `scenevoice tools check --tool scenevoice-local` or click **Check again** on **Local tools** in the web app) and starts it on demand for local voices (`--model local-kokoro`, `local-kitten`, `local-piper`, `local-pocket`, `local-custom`) and offline line timing (`--aligner local`).

For advanced setups with your own loopback OpenAI-compatible server:

- **Local HTTP TTS server (`--model local-http`)** via `SCENEVOICE_LOCAL_HTTP_URL` (and optional `SCENEVOICE_LOCAL_HTTP_MODEL`) for `POST /v1/audio/speech`.
- **Local HTTP ASR server (`--aligner local-http`)** via `SCENEVOICE_LOCAL_HTTP_ASR_URL` (optional; falls back to `SCENEVOICE_LOCAL_HTTP_URL` when unset) and optional `SCENEVOICE_LOCAL_HTTP_ASR_MODEL` (default `whisper-1`) for `POST /v1/audio/transcriptions`.

For all voice packs (`kokoro`, `kitten`, `piper`, `pocket`, custom ONNX) and OS notes, see the [local tools setup guide](local-tools.md) (also available inside **Local tools** in the web app). See the [CLI reference](cli.md) for all options.

## Optional: install agent skills

If you use a coding or writing agent that supports the Agent Skills CLI, you can install SceneVoice's public skills:

```bash
npx skills add dtbndr/open-scene-voice
```

This repository ships two skills:

- [`skills/scenevoice-script/SKILL.md`](../skills/scenevoice-script/SKILL.md) — drafting, editing, and validating scene-marked scripts with `scenevoice plan`
- [`skills/scenevoice-produce/SKILL.md`](../skills/scenevoice-produce/SKILL.md) — inspecting local tools, running `--dry-run` preflight, and producing packs or clips with the CLI

## Optional: connect a local MCP client (Claude Desktop, Cursor)

After installing SceneVoice, you can connect any local stdio MCP client (such as Claude Desktop or Cursor) directly to `scenevoice mcp`. Add an entry to your client's MCP configuration file pointing `--workspace` at an absolute folder path for your projects:

```json
{
  "mcpServers": {
    "scenevoice": {
      "command": "scenevoice",
      "args": ["mcp", "--workspace", "/absolute/path/to/workspace"]
    }
  }
}
```

Replace `/absolute/path/to/workspace` with the absolute path to your SceneVoice workspace folder (if omitted, SceneVoice uses `SCENEVOICE_WORKSPACE` or the default `SceneVoice` folder in Documents). Provider keys and local tool settings are configured beforehand via `scenevoice keys` / `scenevoice tools` or `scenevoice web`; see the [CLI reference](cli.md#scenevoice-mcp) for details.

To run the MCP server directly from PyPI without installing `scenevoice` globally, you can launch it with `uvx`:

```json
{
  "mcpServers": {
    "scenevoice": {
      "command": "uvx",
      "args": ["--python", "3.12", "scenevoice", "mcp", "--workspace", "/absolute/path/to/workspace"]
    }
  }
}
```

## Next

Add your voice-provider keys inside SceneVoice (or skip keys if you installed `scenevoice-local`), then follow the screens. The script rules are in the [script guide](script-format.md). What changed in each release is in the [release notes](release-notes.md).

## Uninstall

Follow these steps to remove SceneVoice, the optional local companion, and their files. Steps 1–3 remove the programs, cached models, and settings; Step 4 is optional if you want to keep your projects.

### Step 1: Uninstall the programs

On Mac, Linux, or Windows (PowerShell):

```bash
uv tool uninstall scenevoice
uv tool uninstall scenevoice-local
```

Skip the second line if you never installed the optional `scenevoice-local` companion.

### Step 2: Remove cached local models (if you installed `scenevoice-local`)

On Mac or Linux (default `~/.local/share/scenevoice-local`, or `$XDG_DATA_HOME/scenevoice-local` when `XDG_DATA_HOME` is set):

```bash
rm -rf "${XDG_DATA_HOME:-$HOME/.local/share}/scenevoice-local"
```

On Windows (PowerShell) (default `%LOCALAPPDATA%\scenevoice-local`):

```powershell
Remove-Item -Recurse -Force "$env:LOCALAPPDATA\scenevoice-local"
```

If you set `SCENEVOICE_LOCAL_DATA_DIR` to a custom directory, inspect that directory and remove only the SceneVoice local model files you no longer want.

### Step 3: Remove config, keys, and local tool settings

On Mac or Linux (default `~/.config/scenevoice`, or `$XDG_CONFIG_HOME/scenevoice` when `XDG_CONFIG_HOME` is set):

```bash
rm -rf "${XDG_CONFIG_HOME:-$HOME/.config}/scenevoice"
```

On Windows (PowerShell) (default `%APPDATA%\scenevoice`):

```powershell
Remove-Item -Recurse -Force "$env:APPDATA\scenevoice"
```

If you set `SCENEVOICE_KEYS_FILE` or `SCENEVOICE_TOOLS_FILE` to custom paths, inspect and remove those files yourself.

### Step 4: Optional — remove your project workspace

**Optional:** skip this step if you want to keep your scripts, voiced audio, and packed timelines.

By default, SceneVoice stores projects in:

- Mac or Linux: `~/Documents/SceneVoice`
- Windows: `%USERPROFILE%\Documents\SceneVoice`

If you set `SCENEVOICE_WORKSPACE`, SceneVoice uses that folder instead (which may be a shared folder such as `~/Documents` that also holds unrelated files). **Do not run a recursive delete command on a custom `SCENEVOICE_WORKSPACE` path.** Open the resolved workspace folder in Finder, your file manager, or File Explorer, back up any projects you want to keep, and remove only the SceneVoice project folders you no longer need (or delete the default `SceneVoice` folder itself if you only used the default location).
