# scenevoice-local

Optional offline ONNX voice synthesis (`kokoro`, `kitten`, `piper`), zero-shot English voice cloning (`pocket`), and Whisper `base.en` line-timing companion for [SceneVoice](https://voiceyourscenes.com) (`scenevoice`).

## Install and setup

On Mac or Linux:

```bash
uv tool install --python 3.12 scenevoice-local && scenevoice-local setup --voice-pack kokoro
```

On Windows (PowerShell):

```powershell
uv tool install --python 3.12 scenevoice-local; if ($?) { scenevoice-local setup --voice-pack kokoro }
```

Once installed, SceneVoice detects `scenevoice-local` automatically (`scenevoice tools check --tool scenevoice-local` or **Check again** on **Local tools** in `scenevoice web`).

## Documentation

- [Local tools setup guide](https://github.com/dtbndr/open-scene-voice/blob/main/docs/local-tools.md) — all voice packs (`kokoro`, `kitten`, `piper`, `pocket`) and OS notes
- [SceneVoice repository](https://github.com/dtbndr/open-scene-voice)
- [voiceyourscenes.com](https://voiceyourscenes.com)

## License

[MIT License](https://github.com/dtbndr/open-scene-voice/blob/main/packages/scenevoice-local/LICENSE). `scenevoice-local` depends at runtime on third-party GPL-3.0 packages (`phonemizer-fork` and `espeakng-loader`).
