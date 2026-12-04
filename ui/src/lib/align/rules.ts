// Review's align rules (pure): the aligner choice for every voice, the fingerprint the failure guard is keyed on, and the
// trigger decision for the free auto-start. This is the one aligner rule: Pack no longer aligns (WS58 slice A2).
import { snapshotFor, type Snapshot } from '../api/confirm';
import type { ProjectDetail } from '../api/types';
import type { Aligner } from '../pack/rules';

export interface ReviewAlignOption {
  value: Aligner;
  disabled: boolean;
}
export interface ReviewAlignRules {
  options: ReviewAlignOption[];
  /** The effective choice: the picked one when it is available, else the default. */
  choice: Aligner;
  /** `local` is not offered because the aligner is not ready (and something would be listened to). False while checking. */
  localNotReady: boolean;
  /** True while the aligner's background smoke check is still running (and something would be listened to). */
  localChecking: boolean;
}

/** True while the aligner's background check is running and something would be listened to (0 scenes is a free echo). */
export function localChecking(detail: ProjectDetail): boolean {
  return detail.aligner_checking === true && detail.line_markers?.listen_scenes !== 0;
}

/** The default choice for every voice (owner ruling R6: the voice never limits the aligner): `local` when the aligner is
 * ready by cached smoke check or nothing would be listened to (a count of 0 is a free echo), else `openrouter`. Never an automatic paid fallback. */
export function defaultAligner(detail: ProjectDetail): Aligner {
  return localOffered(detail) ? 'local' : 'openrouter';
}

function localOffered(detail: ProjectDetail): boolean {
  return detail.aligner_ready === true || detail.line_markers?.listen_scenes === 0;
}

/** Local and OpenRouter for every voice. `local` is offered only when the aligner is ready or nothing would be listened to,
 * so the effective choice is never `local` while it is not ready. A refused or missing pick falls back to the default. */
export function reviewAlignRules(detail: ProjectDetail, picked: Aligner | null): ReviewAlignRules {
  const local = localOffered(detail);
  const checking = localChecking(detail);
  const options: ReviewAlignOption[] = [
    { value: 'local', disabled: !local },
    { value: 'openrouter', disabled: false }
  ];
  const usable = options.find((option) => option.value === picked && !option.disabled);
  return { options, choice: usable ? usable.value : defaultAligner(detail), localNotReady: !local && !checking, localChecking: checking };
}

/** Markers state + stale scenes + audio hashes: what the failure guard and a Cancel are keyed on. */
export function alignFingerprint(detail: ProjectDetail): string {
  const markers = detail.line_markers;
  const hashes = (detail.audio?.scenes ?? []).map((scene) => [scene.ordinal, scene.sha256 ?? null]);
  return JSON.stringify([markers?.state ?? null, markers?.stale_scenes ?? [], hashes]);
}

export interface TriggerInput {
  detail: ProjectDetail;
  picked: Aligner | null;
  jobActive: boolean;
  /** The fingerprint of the last auto-start, failure or Cancel (null when none). */
  attempted: string | null;
}

/** The free auto-start: the screen can align, the markers are not fresh (none, unreadable and stale are one class), the
 * effective choice is `local` (OpenRouter never starts on its own, even for a count of 0), the slot is free, and this
 * fingerprint has not been tried (a failure or Cancel stays quiet until something changes). */
export function shouldAutoStart({ detail, picked, jobActive, attempted }: TriggerInput): boolean {
  if (detail.can?.align !== true || detail.line_markers?.state === 'fresh' || jobActive || localChecking(detail)) return false;
  if (reviewAlignRules(detail, picked).choice !== 'local') return false;
  return attempted !== alignFingerprint(detail);
}

/** What a confirmation freezes from one fresh read: the body source for each aligner it offers (`local` only when the aligner is
 * ready, and then a free echo of 0 scenes) plus that read's markers, which the estimate is worded from. */
export interface FrozenConfirm {
  snapshots: { local: Snapshot | null; openrouter: Snapshot };
  markers: ProjectDetail['line_markers'];
}

export function freezeConfirm(fresh: ProjectDetail): FrozenConfirm {
  const of = (aligner: Aligner) => snapshotFor('align', null, fresh, undefined, undefined, { aligner });
  return { snapshots: { local: localOffered(fresh) ? of('local') : null, openrouter: of('openrouter') }, markers: fresh.line_markers };
}

/** The stale scenes a run starting now re-times (a redo changed them); empty for a first run (no markers yet). */
export function retimedScenes(detail: ProjectDetail | null): number[] {
  const markers = detail?.line_markers;
  return markers?.state === 'stale' ? [...markers.stale_scenes] : [];
}

/** The done line's free "Re-time locally": the aligner is ready and some scene would be listened to (an all-record script
 * re-reads the synth record and would change nothing). Shown only on fresh markers by the card. */
export function showLocalRetime(detail: ProjectDetail): boolean {
  return detail.aligner_ready === true && (detail.line_markers?.listen_scenes ?? 0) > 0;
}
