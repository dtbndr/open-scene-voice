// Review's align rules (pure): the aligner choice for every voice, the fingerprint the failure guard is keyed on, and the
// trigger decision for the free auto-start. This is the one aligner rule: Pack no longer aligns (WS58 slice A2).
import { snapshotFor, type Snapshot } from '../api/confirm';
import type { ProjectDetail } from '../api/types';
import { isLocalAligner, type Aligner } from '../pack/rules';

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

/** True while either local aligner's background check is running and something would be listened to (0 scenes is a free echo). */
export function localChecking(detail: ProjectDetail): boolean {
  return (detail.aligner_checking === true || detail.local_http_aligner_checking === true) && detail.line_markers?.listen_scenes !== 0;
}

/** Local starter ASR is offered when ready by cached smoke check or when nothing would be listened to (record-only 0 scenes). */
export function localStarterOffered(detail: ProjectDetail): boolean {
  return detail.aligner_ready === true || detail.line_markers?.listen_scenes === 0;
}

/** Local HTTP ASR is offered when ready by cached smoke check. */
export function localHttpOffered(detail: ProjectDetail): boolean {
  return detail.local_http_aligner_ready === true;
}

/** The default choice for every voice (owner ruling R6: the voice never limits the aligner): `local` when starter ASR is
 * ready, else `local-http` when Local HTTP ASR is ready, else `local` when nothing would be listened to (0 scenes is a free echo),
 * else `openrouter`. Never an automatic paid fallback. */
export function defaultAligner(detail: ProjectDetail): Aligner {
  if (detail.aligner_ready === true) return 'local';
  if (detail.local_http_aligner_ready === true) return 'local-http';
  if (detail.line_markers?.listen_scenes === 0) return 'local';
  return 'openrouter';
}

/** Local starter, Local HTTP, and OpenRouter for every voice. Each local option is offered only when ready (or 0 scenes for starter),
 * so the effective choice is never a disabled aligner. A refused or missing pick falls back to the default. */
export function reviewAlignRules(detail: ProjectDetail, picked: Aligner | null): ReviewAlignRules {
  const starter = localStarterOffered(detail);
  const http = localHttpOffered(detail);
  const checking = localChecking(detail);
  const options: ReviewAlignOption[] = [
    { value: 'local', disabled: !starter },
    { value: 'local-http', disabled: !http },
    { value: 'openrouter', disabled: false }
  ];
  const usable = options.find((option) => option.value === picked && !option.disabled);
  return {
    options,
    choice: usable ? usable.value : defaultAligner(detail),
    localNotReady: !starter && !http && !checking,
    localChecking: checking
  };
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
 * effective choice is a local aligner (`local` or `local-http` — OpenRouter never starts on its own, even for a count of 0),
 * the slot is free, and this fingerprint has not been tried (a failure or Cancel stays quiet until something changes). */
export function shouldAutoStart({ detail, picked, jobActive, attempted }: TriggerInput): boolean {
  if (detail.can?.align !== true || detail.line_markers?.state === 'fresh' || jobActive || localChecking(detail)) return false;
  if (!isLocalAligner(reviewAlignRules(detail, picked).choice)) return false;
  return attempted !== alignFingerprint(detail);
}

/** What a confirmation freezes from one fresh read: the body source for each aligner it offers (`local` and `local-http` only
 * when offered, as free echoes of 0 scenes) plus that read's markers, which the estimate is worded from. */
export interface FrozenConfirm {
  snapshots: { local: Snapshot | null; 'local-http': Snapshot | null; openrouter: Snapshot };
  markers: ProjectDetail['line_markers'];
}

export function freezeConfirm(fresh: ProjectDetail): FrozenConfirm {
  const of = (aligner: Aligner) => snapshotFor('align', null, fresh, undefined, undefined, { aligner });
  return {
    snapshots: {
      local: localStarterOffered(fresh) ? of('local') : null,
      'local-http': localHttpOffered(fresh) ? of('local-http') : null,
      openrouter: of('openrouter')
    },
    markers: fresh.line_markers
  };
}

/** The stale scenes a run starting now re-times (a redo changed them); empty for a first run (no markers yet). */
export function retimedScenes(detail: ProjectDetail | null): number[] {
  const markers = detail?.line_markers;
  return markers?.state === 'stale' ? [...markers.stale_scenes] : [];
}

/** The done line's free "Re-time locally": at least one local aligner is ready and some scene would be listened to (an all-record script
 * re-reads the synth record and would change nothing). Shown only on fresh markers by the card. */
export function showLocalRetime(detail: ProjectDetail): boolean {
  return (detail.aligner_ready === true || detail.local_http_aligner_ready === true) && (detail.line_markers?.listen_scenes ?? 0) > 0;
}
