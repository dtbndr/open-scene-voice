// The Pack page's controller: Pack posts `pack` directly (it never aligns; Review owns that), then the held run and its end, and reveal.
// Job mechanics live in ./job; the page only renders this. Every late answer is checked against the visit (bumped whenever the page follows a project id).
import { api } from '$lib/api/client';
import type { CurrentJob, ProjectDetail, StartBody } from '$lib/api/types';
import { jobs } from '$lib/app.svelte';
import { HeldRun } from '$lib/jobs/held-run.svelte';
import { ownership } from '$lib/voice/guard';
import type { PackFailureView } from './failure';
import { settleRun, startRun, words, type Settled } from './job';
import { PACK_WORDS } from './words';

const OWN_KINDS = ['pack'] as const;

export type PackPhase = 'idle' | 'running' | 'failed' | 'stopped';
/** What the controller uses of the client and the job store (a fake stands in for them in tests). */
export interface PackDeps {
  api: Pick<typeof api, 'project' | 'startJob' | 'getJobByRun' | 'reveal'>;
  jobs: Pick<typeof jobs, 'active' | 'view' | 'refresh' | 'listen'>;
}

export class PackController {
  readonly held = new HeldRun(); // from this page's own 202 or an own live run; never replaced from the store
  detail = $state.raw<ProjectDetail | null>(null);
  problem = $state<string | null>(null);
  notice = $state<string | null>(null);
  phase = $state<PackPhase>('idle');
  failure = $state.raw<PackFailureView | null>(null);
  readonly #id: () => string;
  readonly #api: PackDeps['api'];
  readonly #jobs: PackDeps['jobs'];
  #visit = 0;
  #alive = true;
  #observing = false;
  #lastSeen: CurrentJob | null = null;
  constructor(id: () => string, deps: PackDeps = { api, jobs }) {
    this.#id = id;
    this.#api = deps.api;
    this.#jobs = deps.jobs;
  }

  /** A live job this page is not running: the busy note only, no progress. */
  get foreignBusy(): boolean { return this.#jobs.active && this.phase !== 'running'; }

  #stale(visit: number, mine: string): boolean {
    return !this.#alive || visit !== this.#visit || mine !== this.#id();
  }

  follow(mine: string): void {
    this.#visit += 1;
    this.detail = null;
    this.problem = null;
    this.#clearRun();
    void this.#load(mine, this.#visit);
  }

  #clearRun(): void {
    this.notice = null;
    this.failure = null;
    this.phase = 'idle';
    this.held.clear();
    this.#observing = false;
    this.#lastSeen = null;
  }

  mount(): () => void {
    this.#alive = true;
    const stopListening = this.#jobs.listen(() => this.observe(this.#jobs.view.current));
    return () => {
      this.#alive = false;
      stopListening();
    };
  }

  /** Every new job JSON (poll or stream) is an observation of the held run. */
  see(seen: CurrentJob): void {
    if (seen === this.#lastSeen) return;
    this.#lastSeen = seen;
    void this.observe(seen);
  }

  async #load(mine: string, visit: number): Promise<void> {
    try {
      const fresh = await this.#api.project(mine);
      if (this.#stale(visit, mine)) return;
      this.detail = fresh;
      await this.#adopt(visit, mine, true);
    } catch (error) {
      if (!this.#stale(visit, mine)) this.problem = words(error);
    }
  }

  async #readDetail(visit: number, mine: string): Promise<void> {
    try {
      const fresh = await this.#api.project(mine);
      if (!this.#stale(visit, mine)) this.detail = fresh;
    } catch {
      // The connection watcher reports an unreachable server; the old detail stays.
    }
  }

  /** The one Pack action: no align, no dialog, whatever the markers say (rule 16: scenes without fresh markers get scene markers only). */
  async run(): Promise<void> {
    if (this.phase === 'running') return;
    this.notice = null;
    this.failure = null;
    await this.#start({ kind: 'pack' }, this.#id(), this.#visit);
  }

  /** Back from a failure or a stop: clear them and show the idle page again (the detail stays). */
  back(): void {
    this.failure = null;
    this.notice = null;
    this.phase = 'idle';
  }

  /** Try again on a failure or a stop: the pack again (it is free and never re-aligns). */
  async retry(): Promise<void> {
    await this.run();
  }

  async #start(body: StartBody, mine: string, visit: number): Promise<void> {
    this.held.clear();
    this.phase = 'running';
    const result = await startRun(this.#api.startJob, mine, body);
    if (this.#stale(visit, mine)) return; // a late answer for another visit changes nothing here
    if (!result.ok) {
      this.phase = 'idle';
      this.notice = result.text;
      if (result.reread) await this.#readDetail(visit, mine);
      else if (result.lost) await this.#adopt(visit, mine);
      return;
    }
    this.held.accept(mine, mine, result.accepted);
    await this.observe(result.accepted);
  }

  /** Re-entry, or a lost start answer (the job may be running): an own live run is held, only when none is. */
  async #adopt(visit: number, mine: string, throws = false): Promise<void> {
    try {
      const current = await this.#jobs.refresh();
      if (this.#stale(visit, mine) || !this.#jobs.active || ownership(current.job, mine, OWN_KINDS) !== 'own') return;
      this.held.adopt(current, mine, OWN_KINDS);
      this.phase = 'running';
    } catch (error) {
      if (throws) throw error; // the page load shows it; a lost-answer adopt leaves it to the connection watcher
    }
  }

  /** The job-end rule: any observation that is not the held run's live JSON settles it (one lookup if it was not seen). */
  async observe(seen: CurrentJob): Promise<void> {
    const run = this.held.run;
    const mine = this.#id();
    const visit = this.#visit;
    if (run === null || this.#observing) return;
    this.#observing = true;
    let settled: Settled;
    try {
      settled = await settleRun(run, seen, this.#api.getJobByRun, 'pack');
    } finally {
      this.#observing = false;
    }
    if (!settled.ended || this.#stale(visit, mine) || this.held.run !== run) return; // a lookup error waits for the next poll
    this.held.clear(); // settle first, then refresh: a slow read must not leave the page on "running"
    if (settled.outcome === 'done') this.phase = 'idle';
    else if (settled.outcome === 'stopped') {
      this.phase = 'stopped';
      this.notice = PACK_WORDS.stoppedFree;
    } else if (settled.outcome === 'failed') {
      this.failure = settled.view as PackFailureView; // settleRun gives a pack run the pack failure view
      this.phase = 'failed';
    }
    await this.#readDetail(visit, mine);
  }

  async reveal(): Promise<void> {
    const mine = this.#id();
    const visit = this.#visit;
    try {
      await this.#api.reveal(mine);
    } catch (error) {
      if (!this.#stale(visit, mine)) this.notice = words(error);
    }
  }
}
