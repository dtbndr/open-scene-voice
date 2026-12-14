// Review's own align run: the free auto-start, the paid path behind its confirmation, the held run and its end. Composed by
// `ReviewController` (detail and visit); never an align as `redoing`. Every late answer is checked against the visit (`stale`).
import { snapshotFor, startBody, type Snapshot } from '$lib/api/confirm';
import { ApiError } from '$lib/api/errors';
import type { CurrentJob, KeyName, StartBody } from '$lib/api/types';
import { HeldRun } from '$lib/jobs/held-run.svelte';
import { missingKeys } from '$lib/keys.svelte';
import type { AlignFailureShown } from '$lib/pack/failure';
import { NO_JOB, cancelRun, settleRun, words } from '$lib/pack/job';
import { isLocalAligner, updatePlan, type Aligner } from '$lib/pack/rules';
import { ownership } from '$lib/voice/guard';
import { currentJob, type AlignHost, type AlignPhase } from './host';
import { alignEnd } from './settle';
import { alignFingerprint, freezeConfirm, localChecking, retimedScenes, reviewAlignRules, shouldAutoStart, type FrozenConfirm, type ReviewAlignRules } from './rules';

const OPENROUTER: KeyName[] = ['OPENROUTER_API_KEY'];

export type { AlignHost, AlignPhase };

export class ReviewAlign {
  readonly held = new HeldRun();
  phase = $state<AlignPhase>('idle');
  /** Frozen when the confirmation opened, from one fresh read: a snapshot per aligner and that read's markers. A post is built from it alone. */
  frozen = $state.raw<FrozenConfirm | null>(null);
  /** The stale scenes this run was started for (empty for a first run or an adopted run): the card says why it runs. */
  retiming = $state.raw<number[]>([]);
  /** A paid run's failure, in plain words. A free run's failure is only `unverified`. */
  failure = $state.raw<AlignFailureShown | null>(null);
  unverified = $state(false);
  popupMissing = $state.raw<KeyName[]>([]);
  notice = $state<string | null>(null);
  /** The creator's pick for this visit; null until picked (the default applies). Never persisted. */
  picked = $state.raw<Aligner | null>(null);
  readonly #host: AlignHost;
  /** The fingerprint of the last auto-start, failure or Cancel: the failure guard. A 409 clears it (the attempt was not made). */
  #attempted: string | null = null;
  #observing = false;
  /** The run in progress cannot spend OpenRouter quota (a local align, or an echo of 0 scenes). */
  #free = false;
  /** A start is in flight: a second press is ignored, not raced. */
  #starting = false;
  /** The paid confirm was opened from the unverified view: dismissing it returns there. */
  #fromUnverified = false;
  constructor(host: AlignHost) {
    this.#host = host;
  }

  /** The aligner the confirmation shows: `local` or `local-http` when picked there and offered by the frozen read, else `openrouter`. */
  get dialogChoice(): Aligner {
    if (this.picked === 'local' && this.frozen?.snapshots.local) return 'local';
    if (this.picked === 'local-http' && this.frozen?.snapshots['local-http']) return 'local-http';
    return 'openrouter';
  }
  get snapshot(): Snapshot | null {
    return this.frozen ? (this.frozen.snapshots[this.dialogChoice] ?? null) : null;
  }
  get running(): boolean {
    return this.phase === 'running';
  }
  get rules(): ReviewAlignRules | null {
    const detail = this.#host.detail();
    return detail ? reviewAlignRules(detail, this.picked) : null;
  }
  get ownView(): boolean {
    return this.held.run !== null && this.#host.deps.jobs.view.current.job?.run === this.held.run;
  }
  get cancelling(): boolean {
    return this.held.stopping || (this.ownView && this.#host.deps.jobs.view.current.state === 'cancelling');
  }
  get counts(): { done: number; total: number } | null {
    return this.ownView ? this.#host.deps.jobs.counts : null;
  }
  /** A live job this page does not own: the card is idle and says so. */
  get foreignBusy(): boolean {
    return this.#host.deps.jobs.active && this.phase !== 'running';
  }

  /** A new visit: the choice, the guard and every run state start over. */
  follow(): void {
    this.phase = 'idle';
    this.frozen = null;
    this.retiming = [];
    this.failure = null;
    this.unverified = false;
    this.popupMissing = [];
    this.notice = null;
    this.picked = null;
    this.held.clear();
    this.#attempted = null;
    this.#observing = false;
    this.#free = false;
    this.#fromUnverified = false;
  }

  /** The creator's pick. It never starts anything: auto-start only applies to missing or stale markers, and a paid run only
   * from `start` then `confirm`. */
  choose(choice: Aligner): void {
    this.picked = choice;
  }

  /** The free auto-start, evaluated on load, after each detail refresh and on any job end. Idempotent: the fingerprint is
   * marked before the first await, so concurrent evaluations post at most once. */
  async maybeAutoStart(): Promise<void> {
    const detail = this.#host.detail();
    if (!detail || (this.phase !== 'idle' && this.phase !== 'failed' && this.phase !== 'stopped')) return;
    const attempted = this.#attempted;
    if (!shouldAutoStart({ detail, picked: this.picked, jobActive: this.#host.deps.jobs.active, attempted })) return;
    this.#attempted = alignFingerprint(detail);
    try {
      const choice = reviewAlignRules(detail, this.picked).choice;
      const snapshot = snapshotFor('align', null, detail, undefined, undefined, { aligner: choice });
      await this.#post(startBody(snapshot));
    } catch {
      this.#attempted = null; // the snapshot could not be built (no revision yet): nothing was attempted
    }
  }

  /** [Align] or Retry: a fresh read, then the plan. Free (local, or nothing to listen to) posts the echo with no dialog and
   * no key check; OpenRouter checks the key, then opens the confirmation. A paid run never posts from here (see `confirm`). */
  async start(localOnly = false): Promise<void> {
    if (this.phase === 'running' || this.#starting) return;
    this.#starting = true;
    const mine = this.#host.id();
    const visit = this.#host.visit();
    this.notice = null;
    this.failure = null;
    this.unverified = false;
    this.frozen = null;
    this.popupMissing = [];
    this.phase = 'idle';
    try {
      await this.#host.readDetail();
      const fresh = this.#host.detail();
      if (this.#host.stale(visit, mine) || !fresh || updatePlan(fresh) === 'unavailable') return;
      // Paid call without confirm: while checking, never default to OpenRouter, key popup, or paid confirm.
      // Explicit "Re-time with OpenRouter…" (picked === 'openrouter') still works.
      if (localChecking(fresh) && this.picked !== 'openrouter') return;
      const choice = reviewAlignRules(fresh, this.picked).choice;
      if (localOnly && !isLocalAligner(choice)) return; // never a silent paid fallback from a free button
      if (choice === 'openrouter' && updatePlan(fresh) === 'paid') {
        const missing = missingKeys(OPENROUTER, await this.#host.deps.api.keys());
        if (this.#host.stale(visit, mine)) return;
        if (missing.length > 0) {
          this.popupMissing = missing;
          this.phase = 'popup';
          return;
        }
        this.frozen = freezeConfirm(fresh);
        this.phase = 'confirming';
        return;
      }
      await this.#post(startBody(snapshotFor('align', null, fresh, undefined, undefined, { aligner: choice })));
    } catch (error) {
      if (!this.#host.stale(visit, mine)) this.notice = words(error);
    } finally {
      this.#starting = false;
    }
  }

  /** "Re-time with OpenRouter…": the usual fresh read, key check and confirmation; never posts. A pick that reached neither is dropped. */
  async retime(): Promise<void> {
    if (this.phase === 'running' || this.#starting) return;
    const mine = this.#host.id();
    const visit = this.#host.visit();
    const was = this.unverified;
    this.picked = 'openrouter';
    await this.start();
    if (this.#host.stale(visit, mine)) return; // a late answer for another visit writes nothing
    const reached = this.phase === 'confirming' || this.phase === 'popup';
    if (!reached) this.picked = null;
    if (was && reached) this.#fromUnverified = true;
    else if (was && this.phase === 'idle') this.unverified = true; // nothing opened: the unverified view stays
  }

  /** "Re-time locally": the free aligner on fresh markers. Same guards as `retime`; after the fresh read a local aligner must still be
   * offered, else nothing happens (`start` would fall back to the paid key check and confirmation). */
  async retimeLocal(): Promise<void> {
    if (this.phase === 'running' || this.#starting) return;
    const mine = this.#host.id();
    const visit = this.#host.visit();
    const detail = this.#host.detail();
    const pickedEnabled =
      detail !== null &&
      isLocalAligner(this.picked) &&
      reviewAlignRules(detail, this.picked).options.find((option) => option.value === this.picked)?.disabled === false;
    if (!pickedEnabled) {
      this.picked = detail?.aligner_ready === true ? 'local' : 'local-http';
    }
    await this.start(true);
    if (this.#host.stale(visit, mine)) return;
    if (!this.running) this.picked = null; // nothing was posted, or the post failed before running
  }

  dismiss(): void {
    this.frozen = null;
    this.picked = null; // the disclosure's pick ends here
    this.popupMissing = [];
    this.phase = 'idle';
    if (this.#fromUnverified) this.unverified = true; // back on the unverified view: Try again stays
    this.#fromUnverified = false;
  }

  /** The key popup saved: a fresh read and a fresh confirmation. Never posts a paid run. A popup dismissed in the meantime ends here. */
  async afterPopup(): Promise<void> {
    if (this.phase !== 'popup') return;
    this.popupMissing = [];
    this.phase = 'idle';
    await this.start();
  }

  // The only place a paid request is posted: the confirmation's own confirm button, from its frozen snapshot.
  async confirm(): Promise<void> {
    const snapshot = this.snapshot;
    if (snapshot === null || this.phase !== 'confirming') return;
    const body = startBody(snapshot);
    this.frozen = null; // the pick stays through a failure or the key popup (Try again returns to the confirm); a settled done or stopped run clears it
    await this.#post(body);
  }

  /** Back from a failure or a stop: the card shows its idle state again. */
  back(): void {
    this.picked = null;
    this.failure = null;
    this.notice = null;
    this.unverified = false;
    this.#fromUnverified = false;
    this.phase = 'idle';
  }

  async #post(body: StartBody): Promise<void> {
    const mine = this.#host.id();
    const visit = this.#host.visit();
    this.held.clear();
    this.#fromUnverified = false;
    this.#free = isLocalAligner(body.aligner) || body.confirm?.scenes === 0;
    this.retiming = retimedScenes(this.#host.detail());
    this.failure = null;
    this.unverified = false;
    this.notice = null;
    this.phase = 'running';
    let accepted: CurrentJob;
    try {
      accepted = await this.#host.deps.api.startJob(mine, body);
    } catch (error) {
      if (this.#host.stale(visit, mine)) return; // a late answer for another visit changes nothing here
      this.phase = 'idle';
      const status = error instanceof ApiError ? error.status : null;
      if (status === 409) {
        this.#attempted = null; // busy or changed: the attempt was not made, so it is not consumed
        this.notice = words(error);
        if (error instanceof ApiError && error.kind !== 'busy') await this.#host.readDetail().catch(() => undefined);
      } else if (error instanceof ApiError) {
        this.notice = words(error); // a refused request: consumed, never retried on its own
      } else {
        await this.adopt(await currentJob(() => this.#host.deps.jobs.refresh())); // no answer at all: the job may have started anyway
      }
      return;
    }
    if (this.#host.stale(visit, mine)) return;
    this.held.accept(mine, mine, accepted);
    await this.observe(accepted);
  }

  /** Re-entry, or a lost start answer: an own live align is held (and shown with Cancel), only when none is. */
  async adopt(current: CurrentJob): Promise<void> {
    const mine = this.#host.id();
    if (!this.#host.deps.jobs.active || ownership(current.job, mine, ['align']) !== 'own') return;
    this.held.adopt(current, mine, ['align']);
    this.#free = false; // an adopted run is unknown: it keeps the quota wording
    this.phase = 'running';
  }

  /** The job-end rule: any observation that is not the held run's live JSON settles it (one lookup if it was not seen). */
  async observe(seen: CurrentJob): Promise<void> {
    const run = this.held.run;
    const mine = this.#host.id();
    const visit = this.#host.visit();
    if (run === null || this.phase !== 'running' || this.#observing) return;
    this.#observing = true;
    let settled;
    try {
      settled = await settleRun(run, seen, this.#host.deps.api.getJobByRun, 'align');
    } finally {
      this.#observing = false;
    }
    if (!settled.ended || this.#host.stale(visit, mine) || this.held.run !== run) return; // a lookup error waits for the next poll
    this.held.clear(); // settle first, then refresh: a slow read must not leave the card on "running"
    const end = alignEnd(settled, this.#free);
    if (end.clearPick) this.picked = null; // one run per pick: a later redo auto-starts the free aligner again
    this.phase = end.phase;
    if (end.notice) this.notice = end.notice;
    if (end.popup) this.popupMissing = OPENROUTER; // a missing_key failure: retry only from a fresh read, after the save
    if (end.unverified) this.unverified = true;
    if (end.failure) this.failure = end.failure;
    await this.#host.readDetail().catch(() => undefined);
    if (settled.outcome === 'done' && !this.#host.stale(visit, mine)) this.#host.alignDone();
    const detail = this.#host.detail();
    if (settled.outcome !== 'popup' && detail) this.#attempted = alignFingerprint(detail); // failure, Cancel and done stay quiet until something changes
    if (!this.#host.stale(visit, mine)) await this.maybeAutoStart();
  }

  /** Cancel the held align run. A refused Cancel looks the run up once. */
  async cancel(): Promise<void> {
    if (this.phase !== 'running' || this.held.run === null) return;
    const mine = this.#host.id();
    const visit = this.#host.visit();
    const answer = await cancelRun(this.held, this.cancelling, this.#host.deps.api.cancelJob);
    if (answer === null || this.#host.stale(visit, mine)) return;
    this.notice = answer.notice;
    if (answer.lookup) await this.observe(NO_JOB);
  }
}
