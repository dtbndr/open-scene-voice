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

/**
 * Extract Scene 1's spoken text from a SceneVoice script per docs/script-format.md:
 * skip everything up to and including the first column-0 `## ` line (preamble is unspoken),
 * take lines up to the next column-0 `## ` line or EOF, preserve NOTE: and brackets,
 * trim whitespace, cap at 1000 Unicode code points, or return `fallback` if empty/missing.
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
  return capCodePoints(trimmed, AUDITION_MAX_CHARS);
}

/** Confirmation summary line: character count and short model label. */
export function auditionConfirmSummary(characters: number, modelId: string, catalog?: Catalog | null): string {
  const noun = characters === 1 ? 'character' : 'characters';
  const label = modelLabel(catalog, modelId, true);
  return `${characters.toLocaleString('en-GB')} ${noun}, ${label}.`;
}
