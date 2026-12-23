// Pure helpers and UI wording for quick voice auditioning (WS73).
// Code-point counting uses Array.from(text) so counts match Python len(text) and never split UTF-16 surrogate pairs.
import type { Catalog } from '$lib/api/types';
import { modelLabel } from '$lib/voice/flow';

export const AUDITION_MAX_CHARS = 1000;
export const AUDITION_ORDINAL = 0;
export const DEFAULT_SAMPLE_TEXT = 'Welcome back to the channel. Today we are testing this voice.';

export const AUDITION_WORDS = {
  title: 'Test this voice',
  sampleLabel: 'Sample text',
  samplePlaceholder: 'Type or paste a short line to hear this voice...',
  playSample: 'Play sample',
  pauseSample: 'Pause',
  stopSample: 'Stop',
  synthesizing: 'Generating sample...',
  confirmTitle: 'Play a voice sample?',
  confirmQuota: 'This uses your provider quota.',
  back: 'Back',
  overLimit: 'Sample text must be 1,000 characters or fewer.'
} as const;

/** Unicode code-point count matching Python `len(text)`. */
export function codePointLength(text: string): number {
  return Array.from(text).length;
}

/** Cap text to at most `max` Unicode code points without splitting surrogate pairs. */
export function capCodePoints(text: string, max = AUDITION_MAX_CHARS): string {
  const points = Array.from(text);
  return points.length <= max ? text : points.slice(0, max).join('');
}

const DELIVERY_SPANS = new Set(['whisper', 'soft', 'slow', 'fast', 'emphasis']);

interface MarkupPart {
  readonly kind: 'text' | 'escape' | 'open_span' | 'close_span' | 'tag';
  readonly raw: string;
  readonly len: number;
  readonly spanName?: string;
  readonly speakable: boolean;
}

/** Scan text (as Unicode code points) into atomic markup parts without splitting tags or escapes. */
function scanMarkupParts(points: readonly string[]): MarkupPart[] {
  const parts: MarkupPart[] = [];
  let i = 0;
  const n = points.length;

  while (i < n) {
    if (
      points[i] === '\\' &&
      i + 2 < n &&
      ((points[i + 1] === '{' && points[i + 2] === '{') || (points[i + 1] === '}' && points[i + 2] === '}'))
    ) {
      const raw = points[i] + points[i + 1] + points[i + 2];
      parts.push({ kind: 'escape', raw, len: 3, speakable: true });
      i += 3;
      continue;
    }

    if (points[i] === '{' && i + 1 < n && points[i + 1] === '{') {
      let close = -1;
      for (let j = i + 2; j + 1 < n; j += 1) {
        if (points[j] === '\n') break;
        if (points[j] === '}' && points[j + 1] === '}') {
          close = j;
          break;
        }
      }
      if (close !== -1) {
        const inner = points.slice(i + 2, close).join('');
        const raw = points.slice(i, close + 2).join('');
        const len = close + 2 - i;
        if (DELIVERY_SPANS.has(inner)) {
          parts.push({ kind: 'open_span', raw, len, spanName: inner, speakable: false });
        } else if (inner.startsWith('/') && DELIVERY_SPANS.has(inner.slice(1))) {
          parts.push({ kind: 'close_span', raw, len, spanName: inner.slice(1), speakable: false });
        } else {
          parts.push({ kind: 'tag', raw, len, speakable: false });
        }
        i = close + 2;
        continue;
      }
    }

    const ch = points[i];
    parts.push({ kind: 'text', raw: ch, len: 1, speakable: ch.trim() !== '' });
    i += 1;
  }

  return parts;
}

/**
 * Truncate Scene 1 text to at most `max` Unicode code points while preserving valid markup:
 * never splits inside `{{...}}`, `\{{`, or `\}}`; closes an open Tier 2 delivery span within
 * budget if it retains non-whitespace speakable text (else rolls back before its opener);
 * returns `fallback` if the resulting prefix has zero speakable text.
 */
function truncateMarkupSafe(trimmed: string, max: number, fallback: string): string {
  const points = Array.from(trimmed);
  if (points.length <= max) return trimmed;

  const parts = scanMarkupParts(points);
  const kept: MarkupPart[] = [];
  let used = 0;
  let openSpan: { name: string; index: number } | null = null;

  for (const part of parts) {
    if (used + part.len > max) break;
    kept.push(part);
    used += part.len;
    if (part.kind === 'open_span' && openSpan === null && part.spanName) {
      openSpan = { name: part.spanName, index: kept.length - 1 };
    } else if (part.kind === 'close_span' && openSpan !== null && openSpan.name === part.spanName) {
      openSpan = null;
    }
  }

  let closingTag = '';
  if (openSpan !== null) {
    const candidateClose = `{{/${openSpan.name}}}`;
    const closeLen = codePointLength(candidateClose);
    while (used + closeLen > max && kept.length > openSpan.index + 1) {
      const removed = kept.pop()!;
      used -= removed.len;
    }
    while (
      kept.length > openSpan.index + 1 &&
      kept[kept.length - 1].kind === 'text' &&
      kept[kept.length - 1].raw === '\\'
    ) {
      const removed = kept.pop()!;
      used -= removed.len;
    }
    const hasSpanSpeech = kept.slice(openSpan.index + 1).some((part) => part.speakable);
    if (used + closeLen <= max && hasSpanSpeech) {
      closingTag = candidateClose;
    } else {
      kept.length = openSpan.index;
    }
  }

  if (!kept.some((part) => part.speakable)) return fallback;
  return (kept.map((part) => part.raw).join('') + closingTag).trimEnd();
}

/**
 * Extract Scene 1's spoken text from a SceneVoice script per docs/script-format.md:
 * skip everything up to and including the first column-0 `## ` line (preamble is unspoken),
 * take lines up to the next column-0 `## ` line or EOF, preserve NOTE: and brackets,
 * trim whitespace, cap at 1000 Unicode code points without breaking markup, or return `fallback` if empty/missing.
 */
export function extractSceneOneSample(
  scriptText: string | null | undefined,
  fallback = DEFAULT_SAMPLE_TEXT
): string {
  if (!scriptText) return fallback;
  const lines = scriptText.split(/\r?\n/);
  const firstHeading = lines.findIndex((line) => line.startsWith('## '));
  if (firstHeading === -1) return fallback;
  const bodyLines: string[] = [];
  for (let i = firstHeading + 1; i < lines.length; i += 1) {
    if (lines[i].startsWith('## ')) break;
    bodyLines.push(lines[i]);
  }
  const trimmed = bodyLines.join('\n').trim();
  if (trimmed === '') return fallback;
  return truncateMarkupSafe(trimmed, AUDITION_MAX_CHARS, fallback);
}

/** Confirmation summary line: character count and short model label. */
export function auditionConfirmSummary(characters: number, modelId: string, catalog?: Catalog | null): string {
  const noun = characters === 1 ? 'character' : 'characters';
  const label = modelLabel(catalog, modelId, true);
  return `${characters.toLocaleString('en-GB')} ${noun}, ${label}.`;
}
