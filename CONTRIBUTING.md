# Contributing to SceneVoice

Thanks for your interest in contributing to SceneVoice.

## Before you start

- Read [`SPEC.md`](SPEC.md) for the product boundary. SceneVoice stays intentionally small: the CLI and the local Web Studio, without extra features or formats no editor has asked for.
- For larger changes, new providers, or UX changes, open a GitHub issue first to align on scope before writing code.
- See [`docs/architecture.md`](docs/architecture.md) for how the CLI stages, web server, and UI fit together, and [`AGENTS.md`](AGENTS.md) for repo guardrails.

## Development setup

### Python (CLI, web server, and `scenevoice-local`)

Python 3.12 is required (pinned in `mise.toml`). Never install packages into your system Python.

```bash
# Option A: mise + uv
mise install
uv pip install -r requirements.txt

# Option B: uv directly
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

### Frontend (`ui/` Web Studio and `site/` website)

Node `>= 22` is required when modifying `ui/` or `site/`:

```bash
cd ui && npm ci    # Web Studio
cd site && npm ci  # Marketing site
```

## Running checks

Run the relevant checks before opening a pull request.

### Python

```bash
.venv/bin/pytest
.venv/bin/ruff check src packages/scenevoice-local/src tests
.venv/bin/mypy
```

**Important:** Hosted TTS and ASR calls cost quota. Never call a live provider API in tests; use offline fixtures.

### Web Studio (`ui/`) and website (`site/`)

When touching `ui/` or `site/`, run inside that directory:

```bash
npm run check && npm run check:security && npm test && npm run build
```

## Pull requests

- Keep pull requests focused on one change.
- Add or update tests alongside behavior changes.
- Add a brief user-facing entry to [`docs/release-notes.md`](docs/release-notes.md) when a change affects end users.
- Never commit `.env`, API keys, or other secrets (keep `.env.example` updated if you add a new environment variable).
- By submitting a pull request, you agree that your contributions are licensed under the project's [MIT License](LICENSE).

## Community and security

- All participation is governed by our [Code of Conduct](CODE_OF_CONDUCT.md).
- To report a security vulnerability, follow [`SECURITY.md`](SECURITY.md) rather than opening a public issue.
