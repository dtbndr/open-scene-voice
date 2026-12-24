---
name: scenevoice-script
description: "Write, edit, and validate SceneVoice Markdown scripts with portable {{...}} markup and scenevoice plan verification."
---

# SceneVoice Script Authoring

Use this workflow when drafting, editing, or troubleshooting a plain-text SceneVoice script before synthesis.

Full reference: [docs/script-format.md](https://github.com/dtbndr/open-scene-voice/blob/main/docs/script-format.md)

## 1. Structure scenes

- Start each scene with `## <Title>` at column 0 (`## ` followed by any non-blank title).
- Scene titles are labels for the timeline and are never spoken or parsed as markup.
- Text before the first `## ` line is ignored (safe for working notes).
- Everything under a `## ` heading is spoken verbatim — there is no comment syntax.
- Every scene must contain speakable text (no empty scenes or markup-only bodies).

## 2. File encoding and line endings

- Save as plain UTF-8 with LF (`\n`) line endings.
- Do not include a UTF-8 BOM, CRLF/CR line endings, tabs (U+0009), or other control characters; `scenevoice plan` rejects them.

## 3. Portable `{{...}}` markup

Use SceneVoice portable markup instead of raw provider tags (`[...]`, `<...>`), which are unportable and may be spoken aloud.

- **Pauses (all models):**
  - Default and presets: `{{pause}}` (500ms), `{{pause:short}}` (300ms), `{{pause:medium}}` (500ms), `{{pause:long}}` (1000ms).
  - Explicit duration (`100ms`–`3000ms` or `0.1s`–`3s`): e.g. `{{pause:750ms}}`, `{{pause:1.5s}}`.
  - Place sentence punctuation before a trailing pause (e.g. `Hello. {{pause:500ms}}`) so split-pause models do not send stray punctuation chunks.
- **Vocal cues:** `{{breath}}`, `{{sigh}}`, `{{gasp}}`, `{{laugh}}`, `{{chuckle}}`, `{{cough}}`, `{{clear-throat}}`.
- **Delivery spans (non-nested, may span multiple lines and contain pauses/cues):**
  - `{{whisper}}...{{/whisper}}`
  - `{{soft}}...{{/soft}}`
  - `{{slow}}...{{/slow}}`
  - `{{fast}}...{{/fast}}`
  - `{{emphasis}}...{{/emphasis}}`
- **Literal double braces:** escape with `\{{` and `\}}`.

## 4. Validate with `scenevoice plan`

After every draft or edit, run the offline validator and iterate until it exits 0:

```bash
scenevoice plan script.md
```

- On error, read the reported rule and line number, fix the script, and re-run `scenevoice plan script.md`.
- Do not hand-edit `plan.json`; always re-generate it from the script.
