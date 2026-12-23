# Security Policy

## Supported Versions

Security fixes are applied to the latest minor release line and `main`.

| Version | Supported |
| ------- | --------- |
| `0.9.x` / `main` | Yes |
| `< 0.9.0` | No |

## Reporting a Vulnerability

**Please do not open a public GitHub issue for security vulnerabilities.**

Instead, email **hello@voiceyourscenes.com** with:

- Subject line: `[Security] SceneVoice: <brief summary>`
- Affected version or commit hash
- Clear steps to reproduce (or a minimal proof of concept)
- Expected impact and any suggested mitigation

Maintainer acknowledgement is best-effort (typically within a few days). Please allow reasonable time to investigate and release a fix before public disclosure.

## Scope

SceneVoice is a local-first CLI and localhost Web Studio (`127.0.0.1`). Reports are especially valuable for:

- **Credential or API key leakage** — exposing keys from `.env`, the per-user key file, logs, error messages, or unintended outbound requests.
- **Workspace boundary escapes** — path traversal or reading, writing, or deleting files outside the active project or workspace.
- **Local Web Studio access bypasses** — cross-origin (CORS), CSRF, or DNS-rebinding bypasses against the localhost server.
- **Unintended paid provider calls** — triggering billable hosted TTS/ASR requests without explicit user confirmation.
- **UI injection** — XSS or script injection in the Web Studio interface.

## Out of Scope

- Vulnerabilities inside third-party hosted TTS/ASR providers or external local-inference servers not maintained in this repository.
- Scenarios that require local shell or filesystem access the user already controls.
