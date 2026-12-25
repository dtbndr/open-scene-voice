# Security Policy

## Supported Versions

Security fixes are applied to the latest minor release line and `main`.

| Version | Supported |
| ------- | --------- |
| `0.10.x` / `main` | Yes |
| `< 0.10.0` | No |

## Reporting a Vulnerability

**Please do not open a public GitHub issue for security vulnerabilities.**

Instead, email **hello@voiceyourscenes.com** with:

- Subject line: `[Security] SceneVoice: <brief summary>`
- Affected version or commit hash
- Clear steps to reproduce (or a minimal proof of concept)
- Expected impact and any suggested mitigation

Maintainer acknowledgement is best-effort (typically within a few days). Please allow reasonable time to investigate and release a fix before public disclosure.

## Scope

SceneVoice is a local-first CLI, localhost Web Studio (`127.0.0.1`), and local stdio MCP server (`scenevoice mcp`). Reports are especially valuable for:

- **Credential or API key leakage** — exposing keys from `.env`, the per-user key file, logs, error messages, MCP responses, or unintended outbound requests.
- **Workspace boundary escapes** — path traversal, symlink/hard-link/FIFO escapes, or reading, writing, or deleting files outside the active project or workspace.
- **Local Web Studio access bypasses** — cross-origin (CORS), CSRF, or DNS-rebinding bypasses against the localhost server.
- **Unintended paid provider calls** — triggering billable hosted TTS/ASR/LLM or remote voice requests without explicit user confirmation.
- **UI injection** — XSS or script injection in the Web Studio interface.

## Local MCP Server (`scenevoice mcp`) Security Posture

- **Stdio-only local transport:** `scenevoice mcp` speaks pure newline-delimited JSON-RPC over standard input and output, writes diagnostics only to `stderr`, and opens no HTTP/SSE or network listener.
- **Isolated CLI subprocesses:** Every tool delegates to the CLI via `python -I -X utf8 -m scenevoice` using a key-file-only `child_env` (stripping provider key environment variables) and a per-server `0700` `launch_dir` as `cwd` so `./.env` is never read. Child processes run in their own process group/job object and are terminated cleanly on cancellation or server shutdown.
- **Read-only keys and tools boundary:** `scenevoice mcp` exposes only `keys_status`, `tools_status`, and `tools_check`; secret mutation (`keys set`/`remove`) and tool-config mutation (`tools set`/`remove`) are not exposed over MCP.
- **Protected key and tools file guards:** Startup rejects any lexical or resolved overlap between `--workspace` and either `key_file` or `tools_file` (whether those files currently exist or not), and runtime inode/path checks block reads or writes targeting protected files.
- **`dir_fd`-anchored workspace confinement:** Single-file workspace reads and atomic writes go through a `RootHandle` (`dir_fd`-anchored traversal with `O_NOFOLLOW`, `st_nlink == 1`, and regular-file-only checks rejecting FIFOs, devices, and directories; on Windows, reparse-point rejection plus `GetFinalPathNameByHandleW` containment). Multi-file directory CLIs (`synth`, `align`, `pack`, `voices save-design`) run recursive `verify_dir_tree_safe` before execution, single-file CLI inputs are delivered from verified bytes via `stdin` or private `0700` staging directories inside `launch_dir`, and tool outputs/errors normalize workspace paths and scrub host paths.
- **Hybrid paid-call confirmation gate:** Local and free tools run in one step. Hosted paid operations (`synth`, `speak`, `align`, `beats`, and hosted `voices` operations) gate execution behind MCP elicitation when the host client supports it, or a single-use 5-minute `confirm_token` (bounded in-memory store) bound to canonical arguments and input SHA-256. Under the execution lock, the server re-verifies `--dry-run` scope and input SHA-256 before spawning the paid CLI call. When a host client lacks elicitation, the server enforces scope binding, single use, and TTL on `confirm_token`, while user approval of the second tool call depends on the host client's tool-approval prompt.

## Out of Scope

- Vulnerabilities inside third-party hosted TTS/ASR providers or external local-inference servers not maintained in this repository.
- Scenarios that require local shell or filesystem access the user already controls — including concurrent filesystem tampering by another same-UID local OS process on the user's own workspace directory during multi-file directory CLI execution.
