# Writing a script for SceneVoice

A script is a plain text file that is read aloud, scene by scene. Each scene becomes its own audio clip.

## What makes a scene

A scene starts with a line that begins with `## ` (two hashes and a space) at the very start of the line, followed by a title. Everything under that line, up to the next `## ` line or the end of the file, is the scene's text.

```script-valid scenes=2
## Opening
Welcome back to the channel.

## The reveal
Today we open the box.
```

The title is a label for you and the timeline. It is not spoken, and SceneVoice does not read meaning into it, so `## Scene 2 Dance` is as good a title as `## Dance`.

## Everything else is spoken verbatim

Outside of explicit SceneVoice `{{...}}` markup, whatever sits under a scene line is passed through verbatim. There is no comment syntax and no way to hide a line from the voice — if you do not want it said, take it out of the file.

SceneVoice does not scan or escape provider-native tokens such as `[...]` or `<...>` (even when `--strict-markup` is set). Raw provider syntax is unsupported and unportable across models: depending on the provider, it may be spoken aloud or interpreted unpredictably. Use portable `{{...}}` markup for pauses, vocal cues, and delivery spans, and use `\{{` / `\}}` when you want literal double braces in spoken text.

The only text that is not spoken is anything before the first `## ` line. Use that space for a working title or notes to yourself. SceneVoice ignores it completely. If you write a pronunciation list there, it does not change how any word is said.

```script-valid scenes=1
My video: unboxing the new camera
Note to self: check the logo shot before recording.

## Intro
Hello there. Notes written here are spoken verbatim.
```

## Portable markup (`{{...}}`)

SceneVoice supports portable inline markup inside scene bodies using `{{...}}` tags. Scene headings (`## Title`) are never parsed as markup — `{{...}}` in a heading stays literal label text.

When you run `synth` or `speak`, SceneVoice compiles markup deterministically for the target model. Pauses (`{{pause...}}`) work on every model: models without native pause tags (such as `scenevoice-local`, `local-http`, Deepgram, and unmapped OpenRouter models) split spoken text around pauses and stitch exact silence into the WAV, so pause-only markup passes `--strict-markup` on every model. When a hosted model splits a scene or passage into multiple speech requests, SceneVoice prints a `NOTE` naming the request count. Any vocal cue or delivery span a target model does not support is cleanly stripped with a `NOTE` warning, unless you pass `--strict-markup` to fail instead.

`plan.json` keeps raw marked-up scene bodies verbatim, while `align`, `pack` (`scene_manifest.csv` and `resolve_timeline.otio`), and `beats` emit clean spoken text with markup stripped. When you run `align`, SceneVoice reuses free timings saved in `synth_record.json` whenever a scene's WAV digest and stored record text match `plan.json`. Edits that leave stored record text unchanged (such as stitched pause duration edits or equivalent native cue mappings) reuse timings for the existing WAV until you re-run `synth`.

### Pauses and vocal cues (Tier 1)

Point cues stand alone inside a scene body:

- **Pauses:** `{{pause}}` (500ms default), `{{pause:short}}` (300ms), `{{pause:medium}}` (500ms), `{{pause:long}}` (1000ms), or an explicit duration from `100ms` to `3000ms` (or `0.1s` to `3s`, e.g. `{{pause:750ms}}`, `{{pause:1.5s}}`).
  - *Tip:* Put sentence punctuation before a trailing pause (for example `Hello. {{pause:500ms}}` rather than `Hello{{pause:500ms}}.`) so models that synthesize pauses by splitting keep the sentence in a single speech request instead of sending a stray punctuation chunk.
- **Vocal cues:** `{{breath}}`, `{{sigh}}`, `{{gasp}}`, `{{laugh}}`, `{{chuckle}}`, `{{cough}}`, `{{clear-throat}}`.

### Delivery spans (Tier 2)

Wrap a phrase or multiple lines in a matching opening and closing tag (`{{tag}}...{{/tag}}`):

- **Supported spans:** `whisper`, `soft`, `slow`, `fast`, `emphasis`.
- Delivery spans cannot be nested inside another delivery span.
- Multiline spans are allowed, and Tier 1 pauses and vocal cues are allowed inside a span.

### Literal braces

Write `\{{` and `\}}` to keep literal `{{` and `}}` in the spoken text. All other backslashes stay literal.

```script-valid scenes=2
## Opening with {{literal-heading}}
Welcome back. {{pause:short}} {{breath}}
{{whisper}}Watch closely. {{pause:500ms}}
Don't blink.{{/whisper}}

## Closing
Use \{{braces\}} when you need literal double braces. {{chuckle}}
```

## What gets rejected

SceneVoice stops and tells you rather than guessing:

- No `## ` line at all, so there are no scenes.

```script-invalid rule=no-marker
Welcome back to the channel.
Today we open the box.
```

- A scene line with nothing after `## ` (the space is easy to miss), so the scene has no title.

```script-invalid rule=blank-title line=4
## Opening
Welcome back to the channel.

## 
Today we open the box.
```

In that example the heading line is `## ` followed only by spaces, so the title is empty. A bare `##` with nothing after it is not a scene line at all and is read aloud as ordinary text.

- A scene with no text under its heading, or only blank lines.

```script-invalid rule=blank-body line=4
## Opening
Welcome back to the channel.

## The reveal
```

- A tab character (U+0009) anywhere in the file. Tabs are disallowed control characters, even inside a scene's text. In this example the second line starts with a tab:

```script-invalid rule=control line=2
## Opening
	Hello.
```

- Unknown, malformed, unclosed, or nested `{{...}}` markup tags:

```script-invalid rule=markup line=3
## Opening
Welcome back.
{{whisper}}Watch closely.
```

- A scene body that contains only markup tags with no speakable text:

```script-invalid rule=markup line=2
## Opening
{{pause:long}}
```

A line that starts with a space, or with `#` and no space, is just spoken text, not a scene line.

## Saving the file

Save as plain UTF-8 text with LF (Unix) line endings. Files with Windows line endings (CRLF) or old Mac-style bare carriage returns are rejected, so switch your editor to LF before saving. Do not add a byte order mark, and avoid hidden control characters, which sometimes arrive when pasting from a web page or word processor. Files with these problems are rejected.

## Starting from an idea

If you have an idea but no script yet, paste this whole guide into any chat assistant along with your idea, and ask it to write a script that follows the guide. Read through what it gives you and edit it, then save it as described above. SceneVoice will point out anything that doesn't fit the format.
