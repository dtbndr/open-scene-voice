// The settle-to-state mapping of Review's align run (pure; split from `review-align.svelte.ts`, WS59 slice C): what a settled
// job end does to the card. The class applies it; nothing here touches state.
import type { Settled } from '$lib/pack/job';
import type { AlignFailureShown } from '$lib/pack/failure';
import type { AlignPhase } from './host';
import { ALIGN_WORDS } from './words';

export interface AlignEnd {
  phase: AlignPhase;
  /** The Stopped sentence (free: no quota text; paid or unknown: the quota sentence), else null. */
  notice: string | null;
  /** A missing-key failure: the key popup opens. */
  popup: boolean;
  /** A free failure is quiet: markers unverified plus Retry. */
  unverified: boolean;
  /** A paid failure in plain words (the align view; a pack view has no `popup`). */
  failure: AlignFailureShown | null;
  /** The pick ends with the run: on done, on stopped, and on a free failure. A paid failure keeps `openrouter` so Try again returns to the confirm. */
  clearPick: boolean;
}

export function alignEnd(settled: Extract<Settled, { ended: true }>, free: boolean): AlignEnd {
  const end: AlignEnd = { phase: 'idle', notice: null, popup: false, unverified: false, failure: null, clearPick: false };
  if (settled.outcome === 'done') end.clearPick = true;
  else if (settled.outcome === 'stopped') {
    end.phase = 'stopped';
    end.notice = free ? ALIGN_WORDS.stopped : ALIGN_WORDS.stoppedPaid;
    end.clearPick = true;
  } else if (settled.outcome === 'popup') {
    end.phase = 'popup';
    end.popup = true;
  } else if (settled.outcome === 'failed') {
    end.phase = 'failed';
    end.clearPick = free;
    if (free) end.unverified = true;
    else if ('popup' in settled.view) end.failure = settled.view;
  }
  return end;
}
