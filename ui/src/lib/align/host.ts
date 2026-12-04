// What the Review align run needs from its host, and its phases. Split from `review-align.svelte.ts` (WS59 slice C) to keep
// that file under 300 lines; `review-align.svelte.ts` re-exports both, so importers are unchanged.
import type { CurrentJob, ProjectDetail } from '$lib/api/types';
import { NO_JOB } from '$lib/pack/job';
import type { ReviewDeps } from '$lib/voice/review.svelte';

/** What the align run needs from the controller that owns the page's detail and visit. */
export interface AlignHost {
  deps: ReviewDeps;
  id: () => string;
  visit: () => number;
  stale: (visit: number, mine: string) => boolean;
  detail: () => ProjectDetail | null;
  /** Re-read the detail (the controller's guarded read). */
  readDetail: () => Promise<void>;
  /** An own align ended done: the stored line timings are new even if `line_markers` looks the same. */
  alignDone: () => void;
}

export type AlignPhase = 'idle' | 'confirming' | 'popup' | 'running' | 'failed' | 'stopped';

/** The current job, or none when the lookup fails (the connection watcher reports an unreachable server). */
export async function currentJob(refresh: () => Promise<CurrentJob>): Promise<CurrentJob> {
  try {
    return await refresh();
  } catch {
    return NO_JOB;
  }
}
