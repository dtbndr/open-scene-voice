// The Review align card's strings. The wording is owner-approved (WS58 and WS59, 2026-12-02).
// The card and its confirmation are named "line timing" (WS58 slice F): "markers" and "align" stay off the Review screen. Words that already exist (the option labels, hints, the not-installed hint, Cancel, the OpenRouter failure
// sentences) stay in `$lib/pack/words` and are imported, never copied.
import { sceneList } from '../pack/words';

export const ALIGN_WORDS = {
  title: 'Line timing', // the card's title, heading and aria-label (Pack keeps "Line markers")
  reason: 'Timing each line, so the text lights up as it plays',
  notChecked: 'Lines not timed yet.',
  checking: 'Checking whether local line timing is ready…',
  unverified: 'Lines not verified.',
  alignButton: 'Time lines',
  retime: 'Re-time with OpenRouter…', // the quiet disclosure on the done line
  retimeLocal: 'Re-time locally', // the quiet free button on the done line, next to the OpenRouter one
  stopped: 'Stopped.', // a free (local) run stopped, no quota text
  stoppedPaid: 'Stopped. A scene being listened to when you stopped may still have used OpenRouter quota.', // a paid or unknown run stopped
  dialogTitle: 'Time the lines', // the confirmation's title
  quota: 'This uses your OpenRouter quota.',
  busy: 'SceneVoice is busy with another job. Timing works again when it finishes.'
} as const;

const upper = (text: string) => `${text.charAt(0).toUpperCase()}${text.slice(1)}`;

/** The done line (WS58 slice F): "Lines timed for all 4 scenes" / "Lines timed for 1 scene". */
export function checkedLine(scenes: number): string {
  return `Lines timed for ${scenes === 1 ? '1 scene' : `all ${scenes} scenes`}`;
}

/** The running reason after a redo (WS58 slice F): "Scene 2 changed, so lines are re-timed."; with no
 * stale scene known it is the plain reason. */
export function reasonLine(scenes: readonly number[]): string {
  return scenes.length === 0 ? ALIGN_WORDS.reason : `${upper(sceneList(scenes))} changed, so lines are re-timed.`;
}

/** "1 scene to listen to" / "4 scenes to listen to" (WS58). */
export function listenCount(count: number): string {
  return `${count === 1 ? '1 scene' : `${count} scenes`} to listen to`;
}

/** The estimated price, worded (WS58). */
export const PRICE_WORDS = {
  under: 'under 1 cent',
  about: (dollars: string) => `about $${dollars}`
} as const;

/** The card's status line for markers that are not fresh (WS58 slice F): "Scene 2 changed. Its lines need
 * re-timing." for one listed stale scene, "Scenes 2 and 5 changed. Their lines need re-timing." for more (the scene list wording
 * is shared with Pack), else "Lines not timed yet.". */
export function statusLine(markers: { stale_scenes: number[] } | undefined): string {
  const scenes = markers?.stale_scenes ?? [];
  if (scenes.length === 0) return ALIGN_WORDS.notChecked;
  return `${upper(sceneList(scenes))} changed. ${scenes.length === 1 ? 'Its' : 'Their'} lines need re-timing.`;
}
