# SceneVoice

A local CLI that turns a scene-marked creator script into a DaVinci Resolve timeline with the voiceover linked, scene and line markers set, and a `scene_manifest.csv` for editors we do not support. Open source under the MIT License for self-use by video creators and editors; it also supports the done-for-you [Voice Your Scenes](https://voiceyourscenes.com) service. The product boundary is in [`SPEC.md`](SPEC.md).

## Usage

The pipeline is `plan`, `synth`, `align`, `pack`, run in that order. Keep the plan file: `synth`, `align` and `pack` all read it. The other commands (`beats`, `keys`, `speak`, `tools`, `voices`, `web`) are in the [command reference](docs/cli.md).

```bash
scenevoice plan sample/scripts/short.md > plan.json
scenevoice synth plan.json --out out --voice Leda --model google/gemini-3.8-flash-lite-tts
scenevoice align plan.json out
scenevoice pack plan.json out --editor resolve
```

The result in `out/` is a DaVinci Resolve timeline (`resolve_timeline.otio`) with the scene audio linked, scene markers and line markers, ready to import in one step, plus `scene_manifest.csv` for editors we do not support.

`synth` makes hosted text-to-speech calls (except with local starter models or `local-http`, where SceneVoice sends no saved keys and makes no direct hosted call), `align` may make hosted transcription calls, and `beats` makes a hosted language-model call that sends your script text to OpenRouter to plan each scene's visual beats; each needs credentials (OpenRouter uses `OPENROUTER_API_KEY`), and uses provider quota, where it calls. Run `scenevoice <command> --help` for all options. What `pack` writes and where, and what `--editor` adds, is in the [CLI reference](docs/cli.md) and the manifest columns are in [SPEC.md](SPEC.md); `align` is in the [CLI reference](docs/cli.md). To redo one scene, see `synth --scene` in the [CLI reference](docs/cli.md).

## More

- Setup, lint and typecheck, and contributor and agent rules: [`AGENTS.md`](AGENTS.md)
- How the stages fit together: [`docs/architecture.md`](docs/architecture.md)
- Every command and option, with examples: [`docs/cli.md`](docs/cli.md)
- Install on Mac, Linux or Windows (experimental) without writing code: [`docs/install.md`](docs/install.md)
- Uninstall SceneVoice, local models, and settings: [`docs/install.md#uninstall`](docs/install.md#uninstall)
- Optional local voice and line-timing tool setup (BYOLI): [`docs/local-tools.md`](docs/local-tools.md)

## Contributing

Source and issues: <https://github.com/dtbndr/open-scene-voice>.

Contributions are welcome. Open an issue, start a discussion, or send a pull request.

## License and names

The code is licensed under the [MIT License](LICENSE). "SceneVoice" and "Voice Your Scenes", along with associated brand assets and marketing copy, are the marks and property of Abhishek Mukherjee; the license covers the code only and grants no rights to those names, brand assets, or marketing copy.

The optional `scenevoice-local` companion package (`packages/scenevoice-local/`) is also MIT-licensed, and depends at runtime on third-party packages under GPL-3.0 (`phonemizer-fork` and `espeakng-loader`).
