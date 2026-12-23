// The review page's controller: the current scene, the one-scene redo (its confirmation is the only place a paid job is
// posted from here), the held run and the job-end rule. It reuses the shared pure rules (job-end, guard) and HeldRun; the
// page only renders it. Every late answer is checked against the visit (bumped whenever the page follows a project id).
import { api } from '$lib/api/client';
import { snapshotFor, startBody, type Snapshot } from '$lib/api/confirm';
import { ApiError, FIXED_MESSAGE, NetworkError } from '$lib/api/errors';
import type { Catalog, CurrentJob, ProjectDetail } from '$lib/api/types';
import { jobs } from '$lib/app.svelte';
import type { ProjectDetailStore } from '$lib/project-detail.svelte';
import { ReviewAlign } from '$lib/align/review-align.svelte';
import { player as sharedPlayer, type Player } from '$lib/player.svelte';
import { audioUrl } from '$lib/api/client';
import { ReviewPlayback } from './review-playback.svelte';
import { ReviewTimings } from './review-timings.svelte';
import { HeldRun } from '$lib/jobs/held-run.svelte';
import { providerName } from './failure';
import type { VoiceFailure } from './flow';
import { providerOf } from './flow';
import { ownership } from './guard';
import { cancelAnswer, resolveEnd, type EndVerdict } from './job-end';
import { deriveMarkupWarnings, targetSceneForReview } from './markup';
import { redoState, runWords, stepScene } from './review';

/** What the controller uses of the client and the job store (a fake stands in for them in tests). */
export interface ReviewDeps {
  api: Pick<typeof api, 'project' | 'catalog' | 'keys' | 'startJob' | 'cancelJob' | 'getJobByRun'> & Partial<Pick<typeof api, 'timings'>>;
  jobs: Pick<typeof jobs, 'active' | 'view' | 'counts' | 'refresh' | 'listen'>;
}

const OWN_KINDS = ['synth-scene'] as const;
const NO_JOB: CurrentJob = { state: 'idle', job: null }; // forces the one lookup of the held run

function words(error: unknown): string {
  return error instanceof ApiError || error instanceof NetworkError ? error.message : FIXED_MESSAGE;
}

export class ReviewController {
  readonly held = new HeldRun(); // from this page's own 202 or an own live redo; never replaced from the store
  /** Review's own align run (the free auto-start, the paid path, its held run); never modelled as `redoing`. */
  readonly align: ReviewAlign;
  readonly playback: ReviewPlayback;
  readonly timings: ReviewTimings;
  detail = $state.raw<ProjectDetail | null>(null);
  catalog = $state.raw<Catalog | null>(null);
  problem = $state<string | null>(null);
  notice = $state<string | null>(null);
  failure = $state.raw<VoiceFailure | null>(null);
  snapshot = $state.raw<Snapshot | null>(null);
  scene = $state(1);
  /** The scene of the redo in progress (null when none). */
  redoing = $state<number | null>(null);
  /** The model the redo in progress runs on (the recorded settings'), never the picker's. */
  redoModel = $state('');
  /** The audio element is re-created when this changes, so a finished redo is fetched again. */
  audioNonce = $state(0);
  readonly #id: () => string;
  readonly #api: ReviewDeps['api'];
  readonly #jobs: ReviewDeps['jobs'];
  #visit = 0;
  #alive = true;
  #playedInVisit = false;
  #observing = false;
  #lastSeen: CurrentJob | null = null;
  /** The settle `see` started, and the runs it settled (their job end then reads nothing). */
  #settling: Promise<void> = Promise.resolve();
  #settledRuns = new Set<string>();
  #pollTimer: ReturnType<typeof setTimeout> | undefined;
  constructor(id: () => string, deps: ReviewDeps = { api, jobs }, player: Player = sharedPlayer) {
    this.#id = id;
    this.#api = deps.api;
    this.#jobs = deps.jobs;
    this.align = new ReviewAlign({
      deps,
      id: () => this.#id(),
      visit: () => this.#visit,
      stale: (visit, mine) => this.#stale(visit, mine),
      detail: () => this.detail,
      readDetail: () => this.#readDetail(),
      alignDone: () => this.timings.refresh()
    });
    this.timings = new ReviewTimings({ api: deps.api, id: () => this.#id(), visit: () => this.#visit, stale: (visit, mine) => this.#stale(visit, mine), scene: () => this.scene, player });
    this.playback = new ReviewPlayback({
      player,
      scenes: () => this.detail?.audio?.scenes ?? [],
      urlFor: (ordinal) => {
        const entry = this.detail?.audio?.scenes.find((candidate) => candidate.ordinal === ordinal);
        return entry?.voiced ? audioUrl(this.#id(), ordinal, entry.sha256) : null;
      },
      show: (ordinal) => (this.scene = ordinal),
      stale: () => void this.staleAudio()
    });
  }

  readonly ordinals = $derived((this.detail?.script.scenes ?? []).map((entry) => entry.ordinal));
  readonly entry = $derived(this.detail?.audio?.scenes.find((candidate) => candidate.ordinal === this.scene));
  readonly previous = $derived(stepScene(this.ordinals, this.scene, -1));
  readonly next = $derived(stepScene(this.ordinals, this.scene, 1));
  get ownView(): boolean {
    return this.held.run !== null && this.#jobs.view.current.job?.run === this.held.run;
  }
  get cancelling(): boolean {
    return this.held.stopping || (this.ownView && this.#jobs.view.current.state === 'cancelling');
  }
  get counts() {
    return this.ownView ? this.#jobs.counts : null;
  }
  /** A live job this page is not running greys Redo and shows the busy note only (no foreign progress, no Cancel). */
  get busy(): boolean {
    return this.#jobs.active && this.redoing === null;
  }
  readonly redoWords = $derived(runWords(this.catalog, this.redoModel));
  get redo() {
    return redoState(this.detail?.can, this.busy, this.align.running);
  }
  readonly failedProvider = $derived(providerName(this.catalog ? providerOf(this.catalog, this.detail?.audio?.settings?.model ?? '') : null));

  #stale(visit: number, mine: string): boolean {
    return !this.#alive || visit !== this.#visit || mine !== this.#id();
  }

  /** Start a visit to a project id: another project's page starts from scene 1, whatever it was doing. */
  follow(mine: string): void {
    this.#visit += 1;
    this.detail = null;
    this.catalog = null;
    this.problem = null;
    this.notice = null;
    this.failure = null;
    this.snapshot = null;
    this.scene = 1;
    this.redoing = null;
    this.redoModel = '';
    this.held.clear();
    this.align.follow();
    this.timings.follow();
    this.playback.halt();
    this.#playedInVisit = false;
    this.#observing = false;
    this.#lastSeen = null;
    this.#settledRuns.clear();
    this.#stopPoll();
    void this.#load(mine, this.#visit);
  }

  mount(): () => void {
    this.#alive = true;
    const stopListening = this.#jobs.listen(() => this.#onJobEnd());
    return () => {
      this.#alive = false;
      this.#stopPoll();
      this.playback.halt();
      stopListening();
    };
  }

  #stopPoll(): void {
    if (this.#pollTimer !== undefined) {
      clearTimeout(this.#pollTimer);
      this.#pollTimer = undefined;
    }
  }

  #schedulePoll(mine: string, visit: number): void {
    this.#stopPoll();
    if (this.#stale(visit, mine)) return;
    this.#pollTimer = setTimeout(() => {
      this.#pollTimer = undefined;
      void this.#pollOnce(mine, visit);
    }, 750);
  }

  async #pollOnce(mine: string, visit: number): Promise<void> {
    if (this.#stale(visit, mine)) return;
    try {
      const listed = await this.#api.catalog();
      if (this.#stale(visit, mine)) return;
      this.catalog = listed;
      if (listed.aligner_checking === true || listed.local_http_aligner_checking === true) {
        this.#schedulePoll(mine, visit);
        return;
      }
      await this.#readDetail();
      if (!this.#stale(visit, mine)) await this.align.maybeAutoStart();
    } catch {
      if (!this.#stale(visit, mine)) this.#schedulePoll(mine, visit);
    }
  }

  /** Every new job JSON (poll or stream) is an observation of the held run. */
  see(seen: CurrentJob): void {
    if (seen === this.#lastSeen) return;
    this.#lastSeen = seen;
    // Chain, never replace: the reconcile makes a new view and calls `see` again with nothing held, and the job end must still
    // wait for the first settle. Each settled run is remembered by its id, so the job end it belongs to (and no other) is skipped.
    const runs = [this.held.run, this.align.held.run].filter((run): run is string => run !== null);
    this.#settling = this.#settling.then(async () => {
      await Promise.all([this.observe(seen), this.align.observe(seen)]).catch(() => undefined);
      for (const run of runs) if (this.held.run !== run && this.align.held.run !== run) this.#settledRuns.add(run);
    });
  }

  /** Any job end. An own run (a redo or the align) settles itself first, re-reads the detail once and then checks the auto-start;
   * only a foreign job's end re-reads here, so two reads never race and the trigger never sees a half-updated detail. The page's
   * `see` usually settles the own run before the store calls this, so a settle still in flight (or just finished) is the only read. */
  async #onJobEnd(): Promise<void> {
    await this.#settling;
    const seen = this.#jobs.view.current;
    if (this.held.run !== null || this.align.held.run !== null) {
      await this.observe(seen);
      await this.align.observe(seen);
      return;
    }
    const ended = seen.job?.run;
    if (ended !== undefined && this.#settledRuns.delete(ended)) return; // this end was settled by its own run already
    await this.#readDetail().catch(() => undefined);
    await this.align.maybeAutoStart();
  }

  async #load(mine: string, visit: number): Promise<void> {
    try {
      const [fresh, listed] = await Promise.all([this.#api.project(mine), this.#api.catalog()]);
      if (this.#stale(visit, mine)) return;
      this.catalog = listed;
      this.#put(fresh);
      this.scene = fresh.script.scenes[0]?.ordinal ?? 1;
      await this.#adopt(visit);
      if (this.#stale(visit, mine)) return;
      if (
        fresh.aligner_checking === true ||
        listed.aligner_checking === true ||
        fresh.local_http_aligner_checking === true ||
        listed.local_http_aligner_checking === true
      ) {
        this.#schedulePoll(mine, visit);
      } else {
        await this.align.maybeAutoStart();
      }
    } catch (error) {
      if (!this.#stale(visit, mine)) this.problem = words(error);
    }
  }

  /** Re-entry: an own live redo is shown with Cancel; the run is adopted only when none is held. */
  async #adopt(visit: number): Promise<void> {
    const mine = this.#id();
    try {
      const current = await this.#jobs.refresh();
      if (this.#stale(visit, mine)) return;
      await this.align.adopt(current); // an own align already running (another tab, an earlier visit) is held, not duplicated
      if (!this.#jobs.active || ownership(current.job, mine, OWN_KINDS) !== 'own') return;
      this.held.adopt(current, mine, OWN_KINDS);
      this.redoing = current.job?.scene ?? this.scene;
      this.redoModel = this.detail?.audio?.settings?.model ?? '';
    } catch {
      // The connection watcher reports an unreachable server.
    }
  }

  async #readDetail(): Promise<void> {
    const mine = this.#id();
    const visit = this.#visit;
    const fresh = await this.#api.project(mine);
    if (!this.#stale(visit, mine)) this.#put(fresh);
  }

  /** Every detail read lands here: the timings follow `line_markers`. */
  #put(fresh: ProjectDetail): void {
    this.detail = fresh;
    this.timings.sync(fresh);
  }

  #isVoiced(ordinal: number): boolean {
    return this.detail?.audio?.scenes.some((candidate) => candidate.ordinal === ordinal && candidate.voiced) ?? false;
  }

  /** Prev (and explicit non-autoplay moves): move to the scene and halt any play-through. */
  goto(ordinal: number | null): void {
    if (ordinal === null) return;
    this.playback.halt();
    this.scene = ordinal;
  }

  /** Play/Pause on the current scene: remembers that the user has started listening in this visit. */
  toggle(ordinal: number): void {
    if (this.#isVoiced(ordinal)) this.#playedInVisit = true;
    this.playback.toggle(ordinal);
  }

  /** Next scene: autoplays the next voiced scene once the user has started listening in this visit. */
  nextScene(): void {
    const target = this.next;
    if (target === null) return;
    if (this.#playedInVisit && this.#isVoiced(target)) {
      this.playback.select(target);
      return;
    }
    this.goto(target);
  }

  /** A scene chosen in the list: show it and play it, then on through the voiced scenes after it. */
  select(ordinal: number): void {
    if (this.#isVoiced(ordinal)) this.#playedInVisit = true;
    this.playback.select(ordinal);
  }

  /** "Redo this scene": a fresh read, a one-scene snapshot on the recorded settings, then the confirmation. Never posts. */
  async askRedo(): Promise<void> {
    if (this.redo !== 'ready' || this.redoing !== null) return;
    const mine = this.#id();
    const visit = this.#visit;
    this.notice = null;
    this.failure = null;
    try {
      const fresh = await this.#api.project(mine);
      if (this.#stale(visit, mine)) return;
      this.#put(fresh);
      if (fresh.can?.synth_scene !== true) return;
      const base = snapshotFor('synth-scene', null, fresh, this.scene);
      const markupWarnings = deriveMarkupWarnings(
        targetSceneForReview(fresh, this.scene),
        this.catalog,
        base.model ?? ''
      );
      this.snapshot = Object.freeze({ ...base, markupWarnings });
    } catch (error) {
      if (!this.#stale(visit, mine)) this.notice = words(error);
    }
  }

  /** The scene was voiced again since the page read it: read the detail again and reset the ear-check (a new audio element). */
  async staleAudio(): Promise<void> {
    this.audioNonce += 1;
    this.playback.halt(); // a redo replaces the audio
    await this.#readDetail().catch(() => undefined);
    await this.align.maybeAutoStart();
  }

  /** "Sounds good": saved against the version the player was given; a changed version resets the ear-check. */
  async approve(store: ProjectDetailStore, id: string): Promise<void> {
    const sha256 = this.entry?.sha256;
    if (!sha256) return;
    const answer = await store.setApproved(id, this.scene, sha256, !store.approved(this.scene));
    if (answer === 'changed') await this.staleAudio();
  }

  dismissConfirmation(): void {
    this.snapshot = null;
  }

  // The only place a paid request is posted from this page: the confirmation's own confirm button.
  async confirm(): Promise<void> {
    if (this.snapshot === null || this.redoing !== null) return;
    const body = startBody(this.snapshot);
    const mine = this.#id();
    const visit = this.#visit;
    this.redoing = this.snapshot.scene;
    this.redoModel = this.snapshot.model ?? this.detail?.audio?.settings?.model ?? '';
    this.playback.halt();
    this.snapshot = null;
    this.held.clear();
    let accepted: CurrentJob;
    try {
      accepted = await this.#api.startJob(mine, body);
    } catch (error) {
      if (this.#stale(visit, mine)) return; // a late answer for another visit changes nothing here
      this.redoing = null;
      this.notice = words(error);
      if (error instanceof ApiError && error.status === 409 && error.kind !== 'busy') await this.#readDetail().catch(() => undefined);
      else if (!(error instanceof ApiError)) await this.#adopt(visit); // the job may have started though the answer was lost
      return;
    }
    if (this.#stale(visit, mine)) return;
    this.held.accept(mine, mine, accepted);
    await this.observe(accepted);
  }

  /** The job-end rule: A is the held run; any observation that is not A-live settles (one lookup of A if it was not seen). */
  async observe(seen: CurrentJob): Promise<void> {
    const run = this.held.run;
    const mine = this.#id();
    const visit = this.#visit;
    if (run === null || this.redoing === null || this.#observing) return;
    this.#observing = true;
    let verdict: EndVerdict;
    try {
      verdict = await resolveEnd(run, seen, this.#api.getJobByRun);
    } finally {
      this.#observing = false;
    }
    if (verdict.settle !== 'ended' || this.#stale(visit, mine) || this.held.run !== run) return; // a lookup error waits for the next poll
    this.held.clear(); // settle first, then refresh: a slow read must not leave the page on "running"
    this.redoing = null;
    this.audioNonce += 1;
    this.playback.halt();
    if (verdict.outcome === 'failed') {
      const failure = verdict.failure ?? { kind: 'other' as const, status: null, message: '' };
      this.failure = failure?.kind === 'missing_key' ? { ...failure, kind: 'bad_key' } : failure; // no popup here: "Check my details" opens Keys
    }
    if (verdict.outcome === 'cancelled') this.notice = this.redoWords.stopped;
    await this.#readDetail().catch(() => undefined);
    if (!this.#stale(visit, mine)) await this.align.maybeAutoStart(); // a redo makes the markers stale: the free align follows it
  }

  async cancel(): Promise<void> {
    const mine = this.#id();
    const visit = this.#visit;
    await this.held.cancel(this.cancelling, this.#api.cancelJob).catch(async (error: unknown) => {
      if (this.#stale(visit, mine)) return;
      const answer = cancelAnswer(error);
      this.notice = answer.notice;
      if (answer.lookup) await this.observe(NO_JOB);
    });
  }
}
