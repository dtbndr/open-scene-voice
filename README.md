# SceneVoice

[![PyPI](https://img.shields.io/pypi/v/scenevoice.svg)](https://pypi.org/project/scenevoice/)
[![Windows CI](https://github.com/dtbndr/open-scene-voice/actions/workflows/windows-ci.yml/badge.svg)](https://github.com/dtbndr/open-scene-voice/actions/workflows/windows-ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![MCP Registry](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fregistry.modelcontextprotocol.io%2Fv0.1%2Fservers%2Fio.github.dtbndr%252Fscenevoice%2Fversions%2Flatest&query=%24.server.version&prefix=v&label=MCP%20Registry&logo=modelcontextprotocol&color=6E56CF)](https://registry.modelcontextprotocol.io/?q=io.github.dtbndr%2Fscenevoice)
[![Glama MCP server](https://glama.ai/mcp/servers/dtbndr/open-scene-voice/badges/score.svg)](https://glama.ai/mcp/servers/dtbndr/open-scene-voice)

A local open-source AI voiceover studio (Web Studio and CLI) for scripted video. Write scene-marked scripts, audition, clone, or design voices offline or with your own API keys, revise individual scenes without redoing the video, and export ordered per-scene WAVs, synced scene and line markers (`scene_manifest.csv`), and one-step DaVinci Resolve timelines (`resolve_timeline.otio`).

MIT-licensed — see [voiceyourscenes.com](https://voiceyourscenes.com) for demos and voice samples, and [`SPEC.md`](SPEC.md) for the product boundary.

## CLI pipeline

Run `plan`, `synth`, `align`, and `pack` in order. Keep `plan.json` — `synth`, `align`, and `pack` all read it.

```bash
scenevoice plan sample/scripts/short.md > plan.json
scenevoice synth plan.json --out out --voice Leda --model google/gemini-3.8-flash-lite-tts
scenevoice align plan.json out
scenevoice pack plan.json out --editor resolve
```

This writes `out/resolve_timeline.otio` (ready to import into DaVinci Resolve with linked audio, scene markers, and line markers) alongside `out/scene_manifest.csv`.

- **Web Studio, MCP server, and other commands:** `web`, `mcp`, `speak`, `beats`, `voices`, `tools`, and `keys` are documented in the [CLI reference](docs/cli.md) (or run `scenevoice <command> --help`). For local MCP client setup, see [Install](docs/install.md#optional-connect-a-local-mcp-client-claude-desktop-cursor).
- **Single-scene revisions:** Use `synth --scene` (see the [CLI reference](docs/cli.md)).
- **Credentials and quota:** Hosted `synth`, `align`, and `beats` calls require provider credentials (such as `OPENROUTER_API_KEY`) and use provider quota; local models and `local-http` send no saved keys and make no direct hosted calls.

## Documentation

**For users**
- [Install and uninstall](docs/install.md) — Mac, Linux, and Windows (experimental), no coding required
- [Script format guide](docs/script-format.md) — how to mark scenes and portable markup in a script
- [Local voices and line timing](docs/local-tools.md) — optional offline setup (BYOLI)
- [CLI reference](docs/cli.md) — every command, flag, and output
- [Agent skills](docs/install.md#optional-install-agent-skills) — optional CLI skills ([`scenevoice-script`](skills/scenevoice-script/SKILL.md), [`scenevoice-produce`](skills/scenevoice-produce/SKILL.md))
- [Release notes](docs/release-notes.md) — user-facing changes by version

**For contributors**
- [`CONTRIBUTING.md`](CONTRIBUTING.md) — development setup, checks, and pull request workflow
- [`SPEC.md`](SPEC.md) — product boundary and manifest specification
- [`docs/architecture.md`](docs/architecture.md) — how the CLI stages, web server, MCP server, and UI fit together
- [`AGENTS.md`](AGENTS.md) — setup, lint/typecheck, and contributor guidelines
- [`SECURITY.md`](SECURITY.md) — security scope and vulnerability reporting

## Contributing

Source and issues live at <https://github.com/dtbndr/open-scene-voice>. Contributions are welcome — see [`CONTRIBUTING.md`](CONTRIBUTING.md) before opening an issue, starting a discussion, or sending a pull request.

## License

[MIT License](LICENSE). The optional `scenevoice-local` package (`packages/scenevoice-local/`) is also MIT-licensed and depends at runtime on third-party GPL-3.0 packages (`phonemizer-fork` and `espeakng-loader`).

<!-- mcp-name: io.github.dtbndr/scenevoice -->
