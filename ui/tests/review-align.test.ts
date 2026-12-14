// WS58 slice A1: Review owns align. The trigger and default rules (pure), the price wording, and two controller wiring
// families (paid never posts without its confirm; the free echo posts quietly). Fake client and job store only; no provider call.
// Each test names the rule it pins.
import { describe, expect, it, vi } from 'vitest';
import { estimateLine } from '../src/lib/align/estimate';
import { ALIGN_WORDS, statusLine } from '../src/lib/align/words';
import { alignEnd } from '../src/lib/align/settle';
import { alignFingerprint, defaultAligner, freezeConfirm, reviewAlignRules, shouldAutoStart, showLocalRetime } from '../src/lib/align/rules';
import { ApiError } from '../src/lib/api/errors';
import type { Aligner } from '../src/lib/pack/rules';
import type { CurrentJob, ProjectDetail, StartBody } from '../src/lib/api/types';
import { emptyView } from '../src/lib/jobs/reduce';
import { ReviewController, type ReviewDeps } from '../src/lib/voice/review.svelte';

const REVISION = 'rev-1';
const RUN = 'b'.repeat(32);

type State = 'none' | 'unreadable' | 'fresh' | 'stale';
interface Over {
  state?: State;
  listen?: number;
  ready?: boolean;
  checking?: boolean;
  httpReady?: boolean;
  httpChecking?: boolean;
  align?: boolean;
  hash?: string;
  stale?: number[];
  seconds?: number | null;
  price?: number | null;
}
function detailOf(over: Over = {}): ProjectDetail {
  const {
    state = 'stale',
    listen = 2,
    ready = true,
    checking = false,
    httpReady = false,
    httpChecking = false,
    align = true,
    hash = 'h1',
    stale = [1, 2],
    seconds = null,
    price = null
  } = over;
  return {
    script: { revision: REVISION, scenes: [{ ordinal: 1, characters: 10 }], total_characters: 10 },
    audio: { scenes: [{ ordinal: 1, voiced: true, sha256: hash }], extra_ordinals: [], record: null, settings: { model: 'local-http' } },
    can: { align, synth_scene: true, pack: true },
    line_markers: { state, stale_scenes: stale, listen_scenes: listen, audio_seconds: seconds, hosted_price_usd_per_second: price },
    aligner_ready: ready,
    aligner_checking: checking,
    local_http_aligner_ready: httpReady,
    local_http_aligner_checking: httpChecking
  } as unknown as ProjectDetail;
}
const trigger = (detail: ProjectDetail, over: { picked?: Aligner | null; jobActive?: boolean; attempted?: string | null } = {}) =>
  shouldAutoStart({ detail, picked: over.picked ?? null, jobActive: over.jobActive ?? false, attempted: over.attempted ?? null });

describe('review align trigger and default rule', () => {
  // P0 paid call without confirm: the effective choice openrouter never auto-starts, even when nothing would be listened to.
  it('P0 paid call without confirm: openrouter never auto-starts, even with listen_scenes 0', () => {
    expect(trigger(detailOf({ listen: 0 }), { picked: 'openrouter' })).toBe(false);
    expect(trigger(detailOf({ listen: 3, ready: false }))).toBe(false); // the default is openrouter: no auto-start
  });

  // P1 (the free auto-start): one row per class, with its boundary.
  it.each([
    ['free and not fresh starts', detailOf({ state: 'stale' }), {}, true],
    ['unreadable is the same class as none and stale', detailOf({ state: 'unreadable' }), {}, true],
    ['fresh does not start', detailOf({ state: 'fresh' }), {}, false],
    ['a screen that cannot align does not start', detailOf({ align: false }), {}, false],
    ['a busy job slot does not start', detailOf(), { jobActive: true }, false],
    ['nothing to listen to starts for free whatever the aligner readiness says', detailOf({ listen: 0, ready: false }), {}, true]
  ] as const)('P1 trigger: %s', (_name, detail, over, expected) => {
    expect(trigger(detail, over)).toBe(expected);
  });

  // P1 (failure guard): after a failure or Cancel the same fingerprint stays quiet; a changed one starts again.
  it('P1 failure guard: an unchanged fingerprint stays quiet after a failure or Cancel, a changed one starts', () => {
    const detail = detailOf();
    expect(trigger(detail, { attempted: alignFingerprint(detail) })).toBe(false);
    expect(trigger(detailOf({ hash: 'h2' }), { attempted: alignFingerprint(detail) })).toBe(true);
    expect(alignFingerprint(detailOf({ state: 'none' }))).not.toBe(alignFingerprint(detail));
    expect(alignFingerprint(detailOf({ stale: [2] }))).not.toBe(alignFingerprint(detail));
  });

  // P1 (the default rule, rule 20): local only when ready or nothing to listen to; every voice, never 'none'; a refused pick falls back.
  it.each([
    ['ready: local default', detailOf({ ready: true }), null, 'local', false],
    ['not ready with scenes to listen to: openrouter default and the not-installed hint', detailOf({ ready: false, listen: 3 }), null, 'openrouter', true],
    ['not ready, nothing to listen to: local default', detailOf({ ready: false, listen: 0 }), null, 'local', false],
    ['local picked while not offered: refused', detailOf({ ready: false, listen: 3 }), 'local', 'openrouter', true],
    ['openrouter picked while local is the default: kept', detailOf({ ready: true }), 'openrouter', 'openrouter', false]
  ] as const)('P1 default rule: %s', (_name, detail, picked, choice, notReady) => {
    const rules = reviewAlignRules(detail, picked);
    expect(rules.choice).toBe(choice);
    expect(rules.localNotReady).toBe(notReady);
    expect(rules.options.map((option) => option.value)).toEqual(['local', 'local-http', 'openrouter']);
    expect(rules.options.find((option) => option.value === 'local')?.disabled).toBe(notReady);
    expect(rules.options.find((option) => option.value === 'local-http')?.disabled).toBe(true);
    expect(rules.options.find((option) => option.value === 'openrouter')?.disabled).toBe(false);
  });
});

describe('align estimate wording', () => {
  // P1 (rule 17): round up to the cent, "under 1 cent" below it, the call count only when a field is null, no price at 0 scenes.
  it.each([
    ['just under a cent', 3, 2, 0.004, /under 1 cent/],
    ['exactly one cent', 3, 2, 0.005, /about \$0\.01(?!\d)/],
    ['rounds up, not to nearest', 3, 100, 0.00011, /about \$0\.02/],
    ['float trap: 0.07 is 7 cents', 3, 100, 0.0007, /about \$0\.07(?!\d)/]
  ] as const)('P1 estimate: %s', (_name, listen, seconds, price, expected) => {
    expect(estimateLine(detailOf({ listen, seconds, price }).line_markers)).toMatch(expected);
  });
  it('P1 estimate: a null field falls back to the call count only; nothing to listen to shows no price', () => {
    const fallback = estimateLine(detailOf({ listen: 3, seconds: null, price: 0.001 }).line_markers);
    expect(fallback).toContain('3 scenes');
    expect(fallback).not.toMatch(/\$|cent/);
    expect(estimateLine(detailOf({ listen: 3, seconds: 4, price: null }).line_markers)).not.toMatch(/\$|cent/);
    expect(estimateLine(detailOf({ listen: 0, seconds: 4, price: 0.001 }).line_markers)).not.toMatch(/\$|cent/);
  });
});

function runningJob(state: CurrentJob['state'] = 'running'): CurrentJob {
  return {
    state,
    job: { kind: 'align', mode: null, project: 'p', scene: null, started: true, finished: state !== 'running', completed: state === 'done', total: 0, scenes_done: 0, failure: null, notice: null, run: RUN }
  } as unknown as CurrentJob;
}

function harness(detail: ProjectDetail, over: { keySaved?: boolean; start?: (body: StartBody) => Promise<CurrentJob> } = {}) {
  const posts: StartBody[] = [];
  const state = { active: false, keySaved: over.keySaved ?? false, current: { state: 'idle', job: null } as CurrentJob, gate: null as Promise<void> | null };
  const project = vi.fn(async () => {
    if (state.gate) await state.gate;
    return detail;
  });
  const listeners: (() => Promise<void> | void)[] = [];
  const keys = vi.fn(async () => ({ keys: { OPENROUTER_API_KEY: { saved: state.keySaved } } }));
  const startJob = vi.fn(async (_id: string, body: StartBody) => {
    posts.push(body);
    return over.start ? over.start(body) : runningJob();
  });
  const deps = {
    api: { project, catalog: async () => ({ providers: {} }), keys, startJob, cancelJob: vi.fn(), getJobByRun: async () => runningJob('done') },
    jobs: {
      get active() {
        return state.active;
      },
      get view() {
        return { ...emptyView, current: state.current };
      },
      counts: null,
      refresh: async () => ({ state: 'idle', job: null }),
      listen: (handler: () => Promise<void> | void) => {
        listeners.push(handler);
        return () => undefined;
      }
    }
  } as unknown as ReviewDeps;
  const ctl = new ReviewController(() => 'p', deps);
  ctl.detail = detail;
  return { ctl, posts, keys, state, project, listeners };
}

describe('review align wiring', () => {
  // P0 paid call without confirm: OpenRouter align posts only from confirm(), never from auto-start, Align, or the key popup's save.
  it('P0 paid call without confirm: OpenRouter align posts only after confirm, never auto-starts', async () => {
    const { ctl, posts, keys, state } = harness(detailOf({ ready: false, listen: 2 }));
    await ctl.align.maybeAutoStart();
    expect(posts).toEqual([]); // the default is openrouter: no auto-start
    await ctl.align.start();
    expect(ctl.align.phase).toBe('popup'); // no key saved: the popup, no post
    expect(posts).toEqual([]);
    state.keySaved = true;
    await ctl.align.afterPopup();
    expect(ctl.align.phase).toBe('confirming'); // saving the key opens the confirm, never posts
    expect(posts).toEqual([]);
    expect(keys).toHaveBeenCalled();
    await ctl.align.confirm();
    expect(posts).toEqual([{ kind: 'align', aligner: 'openrouter', confirm: { scenes: 2, revision: REVISION } }]);
  });

  // P0 paid call without confirm: on fresh markers with local as the default, the OpenRouter disclosure reaches the confirm
  // with a frozen snapshot, posts nothing on open, on a radio switch or on dismiss, and leaves the free auto-start working.
  it('P0 paid call without confirm: the OpenRouter disclosure posts only from confirm(), never on open, switch or dismiss', async () => {
    const { ctl, posts, state } = harness(detailOf({ state: 'fresh', ready: true, listen: 2 }));
    state.keySaved = true;
    await ctl.align.retime();
    expect(ctl.align.phase).toBe('confirming');
    expect(ctl.align.snapshot?.aligner).toBe('openrouter');
    expect(posts).toEqual([]);
    ctl.align.choose('local'); // a radio switch inside the dialog
    expect(ctl.align.snapshot).toMatchObject({ aligner: 'local', scenes: 0 });
    ctl.align.choose('openrouter');
    expect(posts).toEqual([]);
    ctl.align.dismiss();
    expect(posts).toEqual([]);
    expect(ctl.align.picked).toBeNull(); // the disclosure's pick does not outlive it: the free auto-start still applies
    ctl.detail = detailOf({ state: 'stale', ready: true, listen: 2 });
    await ctl.align.maybeAutoStart();
    expect(posts).toEqual([{ kind: 'align', aligner: 'local', confirm: { scenes: 0, revision: REVISION } }]);

    const again = harness(detailOf({ state: 'fresh', ready: true, listen: 2 }));
    again.state.keySaved = true;
    await again.ctl.align.retime();
    await again.ctl.align.confirm();
    expect(again.posts).toEqual([{ kind: 'align', aligner: 'openrouter', confirm: { scenes: 2, revision: REVISION } }]);
    await again.ctl.align.observe(runningJob('done'));
    expect(again.ctl.align.picked).toBeNull(); // settled done: the pick ends, the free auto-start applies again
    const local = harness(detailOf({ state: 'fresh', ready: true, listen: 2 }));
    local.state.keySaved = true;
    await local.ctl.align.retime();
    local.ctl.align.choose('local'); // local inside the dialog posts the free echo
    await local.ctl.align.confirm();
    expect(local.posts).toEqual([{ kind: 'align', aligner: 'local', confirm: { scenes: 0, revision: REVISION } }]);
  });

  // P1 (P0 rule: paid call without confirm): after a paid run fails, Try again and the key popup's save return to the
  // OpenRouter confirmation and post nothing; a free local run must not replace the paid pick.
  it('P1 paid call without confirm: Try again and the key save after a failed paid run reach the confirm, posting nothing', async () => {
    const failedJob = (kind: string) =>
      ({ state: 'failed', job: { ...runningJob('failed').job, failure: { kind, status: 401, message: 'no' } } }) as unknown as CurrentJob;
    for (const kind of ['bad_key', 'missing_key']) {
      const { ctl, posts, state } = harness(detailOf({ state: 'fresh', ready: true, listen: 2 }));
      state.keySaved = true;
      await ctl.align.retime();
      await ctl.align.confirm();
      expect(posts).toHaveLength(1);
      await ctl.align.observe(failedJob(kind));
      expect(ctl.align.phase).toBe(kind === 'bad_key' ? 'failed' : 'popup');
      if (kind === 'missing_key') await ctl.align.afterPopup();
      else await ctl.align.start();
      expect(ctl.align.phase).toBe('confirming');
      expect(ctl.align.snapshot?.aligner).toBe('openrouter');
      expect(posts).toHaveLength(1); // nothing new posted
    }
  });

  // P1 (P0 rule: paid call without confirm): a failed free align offers OpenRouter; retime() reaches the confirm, posts nothing,
  // and only confirm() posts the openrouter body. Dismissing returns to the unverified view so Try again stays.
  it('P1 paid call without confirm: retime() from the unverified state reaches the OpenRouter confirm and posts only from confirm()', async () => {
    const failed = { state: 'failed', job: { ...runningJob('failed').job, failure: { kind: 'other', status: 500, message: 'x' } } } as unknown as CurrentJob;
    const { ctl, posts, state } = harness(detailOf({ ready: true, listen: 2 }));
    state.keySaved = true;
    await ctl.align.maybeAutoStart();
    await ctl.align.observe(failed);
    expect(ctl.align.unverified).toBe(true);
    expect(posts).toHaveLength(1);
    await ctl.align.retime();
    expect(ctl.align.phase).toBe('confirming');
    expect(ctl.align.snapshot?.aligner).toBe('openrouter');
    expect(posts).toHaveLength(1);
    ctl.align.dismiss();
    expect(ctl.align.unverified).toBe(true); // back on the unverified view: Try again stays
    await ctl.align.retime();
    await ctl.align.confirm();
    expect(posts[1]).toEqual({ kind: 'align', aligner: 'openrouter', confirm: { scenes: 2, revision: REVISION } });
  });

  // P1 (the free family): the local echo posts with aligner local, no key read, no dialog; at most one auto-start per fingerprint.
  it('P1 free family: the local echo posts with aligner local, no key read, no dialog, once per fingerprint', async () => {
    const { ctl, posts, keys } = harness(detailOf({ ready: true, listen: 4 }));
    await ctl.align.maybeAutoStart();
    await ctl.align.maybeAutoStart();
    expect(posts).toEqual([{ kind: 'align', aligner: 'local', confirm: { scenes: 0, revision: REVISION } }]);
    expect(keys).not.toHaveBeenCalled();
    expect(ctl.align.snapshot).toBeNull();
    expect(ctl.align.phase).toBe('running');
  });

  // P1: Redo is disabled during an own align without the busy paragraph (a foreign job keeps it); "attempt consumed" is set
  // only on a non-409 failure (a 409 never consumes it).
  it('P1 own align: Redo stays disabled without the busy note; attempt consumed only on a non-409 failure', async () => {
    const own = harness(detailOf());
    await own.ctl.align.maybeAutoStart();
    own.state.active = true;
    expect(own.ctl.redo).toBe('aligning');
    const foreign = harness(detailOf());
    foreign.state.active = true;
    expect(foreign.ctl.redo).toBe('busy');

    const busy = harness(detailOf(), { start: async () => { throw new ApiError(409, 'busy', 'busy'); } });
    await busy.ctl.align.maybeAutoStart();
    await busy.ctl.align.maybeAutoStart();
    expect(busy.posts).toHaveLength(2); // a 409 does not consume the attempt
    const failed = harness(detailOf(), { start: async () => { throw new ApiError(500, 'other', 'boom'); } });
    await failed.ctl.align.maybeAutoStart();
    await failed.ctl.align.maybeAutoStart();
    expect(failed.posts).toHaveLength(1); // a non-409 failure does
  });
});

describe('review align local re-time, visit and stop wording', () => {
  // P1 free action never opens a paid confirm and never posts a paid run: "Re-time locally" on fresh markers posts the local
  // echo with no key read and no dialog; a pick that local is no longer offered for (aligner gone) does not fall back to paid.
  it('P1 free family: retimeLocal posts aligner local with no key read or dialog, and never falls back to the paid confirm', async () => {
    const { ctl, posts, keys } = harness(detailOf({ state: 'fresh', ready: true, listen: 2 }));
    await ctl.align.retimeLocal();
    expect(posts).toEqual([{ kind: 'align', aligner: 'local', confirm: { scenes: 0, revision: REVISION } }]);
    expect(keys).not.toHaveBeenCalled();
    expect(ctl.align.snapshot).toBeNull();
    expect(ctl.align.phase).toBe('running');
    await ctl.align.retimeLocal(); // a double press while running posts nothing more
    expect(posts).toHaveLength(1);

    // P0 paid call without confirm (named criterion): the fresh read says local is gone; no key read, no dialog, no post.
    const gone = harness(detailOf({ state: 'fresh', ready: false, listen: 2 }));
    await gone.ctl.align.retimeLocal();
    expect(gone.posts).toEqual([]);
    expect(gone.keys).not.toHaveBeenCalled();
    expect(gone.ctl.align.phase).toBe('idle');
    expect(gone.ctl.align.picked).toBeNull(); // not posted: the pick is cleared
  });

  // P1 free family: the free button shows only when the aligner is installed and some scene would be listened to.
  it('P1 free family: "Re-time locally" shows only with the aligner ready and scenes to listen to', () => {
    expect(showLocalRetime(detailOf({ ready: true, listen: 2 }))).toBe(true);
    expect(showLocalRetime(detailOf({ ready: true, listen: 0 }))).toBe(false); // all-record script: nothing to re-listen
    expect(showLocalRetime(detailOf({ ready: false, listen: 2 }))).toBe(false);
  });

  // P1 visit isolation ("every late answer is checked against the visit"): a re-time whose read lands after the page moved
  // to another project writes no `unverified` or pick onto the new visit.
  it('P1 visit isolation: a retime answered after a visit change writes no state onto the new visit', async () => {
    const { ctl, state } = harness(detailOf({ state: 'fresh', ready: true, listen: 2 }));
    ctl.align.unverified = true;
    let release = () => {};
    state.gate = new Promise<void>((resolve) => (release = resolve));
    const pending = ctl.align.retime();
    ctl.follow('p'); // a new visit: the card starts over
    release();
    await pending;
    expect(ctl.align.unverified).toBe(false);
    expect(ctl.align.picked).toBeNull();
  });

  // P1 free routes show no quota wording; P1 a paid failure's Try again returns to the paid confirm (the pick is kept), a free
  // failure's pick ends so the next auto-start follows the default.
  it.each([
    { name: 'free stop: no quota text', outcome: { ended: true, outcome: 'stopped' }, free: true, notice: ALIGN_WORDS.stopped, clear: true },
    { name: 'paid or adopted stop: the quota sentence', outcome: { ended: true, outcome: 'stopped' }, free: false, notice: ALIGN_WORDS.stoppedPaid, clear: true },
    { name: 'free failure: quiet unverified, pick ends', outcome: { ended: true, outcome: 'failed', view: { heading: 'h', text: 't', buttons: [] } }, free: true, notice: null, clear: true },
    { name: 'paid failure: the pick stays for Try again', outcome: { ended: true, outcome: 'failed', view: { popup: false, heading: 'h', text: 't', buttons: [] } }, free: false, notice: null, clear: false }
  ] as const)('P1 $name', ({ outcome, free, notice, clear }) => {
    const end = alignEnd(outcome as never, free);
    expect(end.notice).toBe(notice);
    expect(end.clearPick).toBe(clear);
    if (free && end.notice) expect(end.notice).not.toMatch(/quota/i);
    if (outcome.outcome === 'failed') expect(end.unverified).toBe(free);
  });
});

describe('review align job end and status', () => {
  // P1 (IC-3, one settle per job end): an own align that settles through the job JSON is the job end's only read and trigger
  // check, in every real ordering; a later foreign end still reads and checks.
  const FOREIGN = { state: 'done', job: { ...runningJob('done').job, project: 'other', kind: 'synth', run: 'c'.repeat(32) } } as unknown as CurrentJob;
  const tick = () => new Promise((resolve) => setTimeout(resolve, 0));

  it('P1 job end (a): the settle still in flight when the listener fires is the only read', async () => {
    const own = harness(detailOf());
    own.ctl.mount();
    await own.ctl.align.maybeAutoStart();
    own.project.mockClear();
    own.state.current = runningJob('done');
    let release = () => {};
    own.state.gate = new Promise<void>((resolve) => (release = resolve));
    own.ctl.see(own.state.current);
    await tick();
    const ended = own.listeners[0]();
    await tick();
    release();
    await ended;
    expect(own.project).toHaveBeenCalledTimes(1);
  });

  it('P1 job end (b): a second see() mid-settle (the reconciled view) does not replace the settle', async () => {
    const own = harness(detailOf());
    own.ctl.mount();
    await own.ctl.align.maybeAutoStart();
    own.project.mockClear();
    own.state.current = runningJob('done');
    let release = () => {};
    own.state.gate = new Promise<void>((resolve) => (release = resolve));
    own.ctl.see(own.state.current);
    await tick();
    own.state.current = runningJob('done'); // a new object: the store's reconcile
    own.ctl.see(own.state.current);
    await tick();
    const ended = own.listeners[0]();
    release();
    await ended;
    await tick();
    expect(own.project).toHaveBeenCalledTimes(1);
    own.state.current = FOREIGN; // the settle finished after the listener: nothing is left over to skip the next end
    await own.listeners[0]();
    expect(own.project).toHaveBeenCalledTimes(2);
  });

  it('P1 job end (c): a later foreign end after an own end still reads and checks the trigger', async () => {
    const own = harness(detailOf());
    own.ctl.mount();
    await own.ctl.align.maybeAutoStart();
    own.state.current = runningJob('done');
    own.ctl.see(own.state.current);
    await tick();
    await own.listeners[0]();
    own.project.mockClear();
    own.state.current = FOREIGN;
    await own.listeners[0]();
    expect(own.project).toHaveBeenCalledTimes(1);
  });

  // P1 (the hosted "changed" state): a listed stale scene is named with the shared scene-list wording; otherwise not checked yet.
  it('P1 status: stale scenes are named, an empty list says not checked yet', () => {
    expect(statusLine({ stale_scenes: [2] })).toBe('Scene 2 changed. Its lines need re-timing.');
    expect(statusLine({ stale_scenes: [2, 5] })).toBe('Scenes 2 and 5 changed. Their lines need re-timing.');
    expect(statusLine({ stale_scenes: [1, 2, 3, 4] })).toBe('4 scenes changed. Their lines need re-timing.');
    expect(statusLine({ stale_scenes: [] })).toBe('Lines not timed yet.');
  });

  // P0 paid call without confirm: while the aligner is checking and something would be listened to, no auto-start,
  // no localNotReady, and Align / Try again (start) never opens the key popup or paid confirm; explicit retime() still works.
  it('P0 paid call without confirm: while aligner is checking with listen_scenes > 0, start() does not open key popup or paid confirm', async () => {
    const checkingDetail = detailOf({ ready: false, checking: true, listen: 2 });
    expect(trigger(checkingDetail)).toBe(false);
    const rules = reviewAlignRules(checkingDetail, null);
    expect(rules.localNotReady).toBe(false);
    expect(rules.localChecking).toBe(true);

    const own = harness(checkingDetail, { keySaved: false });
    own.ctl.mount();
    own.ctl.follow('p');
    await tick();
    await own.ctl.align.start();
    expect(own.ctl.align.phase).toBe('idle');
    expect(own.ctl.align.popupMissing).toEqual([]);
    expect(own.posts).toEqual([]);

    // Explicit "Re-time with OpenRouter…" still opens the key popup / confirmation.
    await own.ctl.align.retime();
    expect(own.ctl.align.phase).toBe('popup');
    expect(own.ctl.align.popupMissing).toEqual(['OPENROUTER_API_KEY']);
  });

  // P1: while checking, ReviewController polls catalog (never project detail), stops when done, re-reads detail once and calls maybeAutoStart.
  it('P1 checking poll: polls catalog without polling project detail, then re-reads detail once and auto-starts', async () => {
    vi.useFakeTimers();
    try {
      const checkingDetail = detailOf({ ready: false, checking: true, listen: 2 });
      const readyDetail = detailOf({ ready: true, checking: false, listen: 2 });
      const own = harness(checkingDetail);
      let catalogCalls = 0;
      const startSpy = vi.fn(async () => runningJob());
      own.ctl = new ReviewController(() => 'p', {
        api: {
          project: own.project,
          catalog: vi.fn(async () => {
            catalogCalls += 1;
            const stillChecking = catalogCalls < 3;
            if (!stillChecking) own.project.mockResolvedValue(readyDetail);
            return { providers: {}, aligner_checking: stillChecking };
          }),
          keys: vi.fn(async () => ({ path: '', keys: {}, ignored_environment: [] })),
          startJob: startSpy,
          cancelJob: vi.fn(async () => ({ cancelling: true })),
          getJobByRun: vi.fn(async () => ({ state: 'idle' as const, job: null }))
        },
        jobs: {
          view: own.state,
          active: false,
          counts: null,
          refresh: vi.fn(async () => ({ state: 'idle', job: null })),
          listen: vi.fn((fn) => {
            own.listeners.push(fn);
            return () => undefined;
          })
        } as unknown as ReviewDeps['jobs']
      });
      const cleanup = own.ctl.mount();
      own.ctl.follow('p');
      await vi.advanceTimersByTimeAsync(0);
      expect(own.project).toHaveBeenCalledTimes(1);

      // Advance past one poll interval: catalog polled, project NOT polled yet
      await vi.advanceTimersByTimeAsync(800);
      expect(catalogCalls).toBe(2);
      expect(own.project).toHaveBeenCalledTimes(1);

      // Advance past next poll: catalog reports aligner_checking: false -> project re-read once and maybeAutoStart fires
      await vi.advanceTimersByTimeAsync(800);
      expect(catalogCalls).toBe(3);
      expect(own.project).toHaveBeenCalledTimes(2);
      expect(startSpy).toHaveBeenCalledTimes(1);

      // Polling stopped
      await vi.advanceTimersByTimeAsync(2000);
      expect(catalogCalls).toBe(3);
      cleanup();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('3-way aligner and dual checking (WS70 slice D2)', () => {
  // P0 paid call without confirm: choosing 'local-http' in ReviewAlignDialog posts { aligner: 'local-http' } with scenes: 0 and NEVER falls through to paid 'openrouter'.
  it('P0 paid call without confirm: choosing local-http in ReviewAlignDialog posts aligner local-http (0 scenes), never openrouter', async () => {
    const { ctl, posts, state } = harness(detailOf({ state: 'fresh', ready: false, httpReady: true, listen: 3 }));
    state.keySaved = true;
    await ctl.align.retime();
    expect(ctl.align.phase).toBe('confirming');
    expect(ctl.align.dialogChoice).toBe('openrouter');

    ctl.align.choose('local-http' as Aligner);
    expect(ctl.align.dialogChoice).toBe('local-http');
    expect(ctl.align.snapshot).toMatchObject({ aligner: 'local-http', scenes: 0 });
    await ctl.align.confirm();
    expect(posts).toEqual([{ kind: 'align', aligner: 'local-http', confirm: { scenes: 0, revision: REVISION } }]);
  });

  // P0 paid call without confirm: shouldAutoStart auto-starts local-http when only local-http is ready, and NEVER auto-starts openrouter.
  it('P0 paid call without confirm: local-http auto-starts as free echo; openrouter never auto-starts', async () => {
    const httpOnly = detailOf({ state: 'stale', ready: false, httpReady: true, listen: 2 });
    expect(trigger(httpOnly)).toBe(true);
    expect(trigger(httpOnly, { picked: 'openrouter' })).toBe(false);

    const { ctl, posts, keys } = harness(httpOnly);
    await ctl.align.maybeAutoStart();
    expect(posts).toEqual([{ kind: 'align', aligner: 'local-http', confirm: { scenes: 0, revision: REVISION } }]);
    expect(keys).not.toHaveBeenCalled();
  });

  // P1 3-way routing: defaultAligner, freezeConfirm, showLocalRetime, and retimeLocal support local, local-http, and openrouter.
  it('P1 3-way rules: defaultAligner, freezeConfirm, showLocalRetime, and retimeLocal handle local-http cleanly', async () => {
    const both = detailOf({ ready: true, httpReady: true, listen: 2 });
    const httpOnly = detailOf({ ready: false, httpReady: true, listen: 2 });
    const recordOnly = detailOf({ ready: false, httpReady: false, listen: 0 });
    const none = detailOf({ ready: false, httpReady: false, listen: 2 });

    expect(defaultAligner(both)).toBe('local');
    expect(defaultAligner(httpOnly)).toBe('local-http');
    expect(defaultAligner(recordOnly)).toBe('local');
    expect(defaultAligner(none)).toBe('openrouter');

    const frozen = freezeConfirm(httpOnly) as unknown as {
      snapshots: { local: unknown; 'local-http': { aligner: string; scenes: number } | null; openrouter: { aligner: string; scenes: number } };
    };
    expect(frozen.snapshots.local).toBeNull();
    expect(frozen.snapshots['local-http']).toMatchObject({ aligner: 'local-http', scenes: 0 });
    expect(frozen.snapshots.openrouter).toMatchObject({ aligner: 'openrouter', scenes: 2 });

    expect(showLocalRetime(httpOnly)).toBe(true);
    expect(showLocalRetime(recordOnly)).toBe(false);

    const { ctl, posts, keys } = harness(detailOf({ state: 'fresh', ready: false, httpReady: true, listen: 2 }));
    await ctl.align.retimeLocal();
    expect(posts).toEqual([{ kind: 'align', aligner: 'local-http', confirm: { scenes: 0, revision: REVISION } }]);
    expect(keys).not.toHaveBeenCalled();
  });

  // P1 dual checking poll: ReviewController polls when local_http_aligner_checking is true even if aligner_checking is false.
  it('P1 dual checking poll: polls catalog while local_http_aligner_checking is true, then re-reads detail and auto-starts local-http', async () => {
    vi.useFakeTimers();
    try {
      const checkingDetail = detailOf({ ready: false, checking: false, httpReady: false, httpChecking: true, listen: 2 });
      const readyDetail = detailOf({ ready: false, checking: false, httpReady: true, httpChecking: false, listen: 2 });
      const own = harness(checkingDetail);
      let catalogCalls = 0;
      const startSpy = vi.fn(async (_id: string, body: StartBody) => {
        own.posts.push(body);
        return runningJob();
      });
      own.ctl = new ReviewController(() => 'p', {
        api: {
          project: own.project,
          catalog: vi.fn(async () => {
            catalogCalls += 1;
            const stillChecking = catalogCalls < 3;
            if (!stillChecking) own.project.mockResolvedValue(readyDetail);
            return {
              providers: {},
              aligner_checking: false,
              local_http_aligner_checking: stillChecking
            };
          }),
          keys: vi.fn(async () => ({ path: '', keys: {}, ignored_environment: [] })),
          startJob: startSpy,
          cancelJob: vi.fn(async () => ({ cancelling: true })),
          getJobByRun: vi.fn(async () => ({ state: 'idle' as const, job: null }))
        },
        jobs: {
          view: own.state,
          active: false,
          counts: null,
          refresh: vi.fn(async () => ({ state: 'idle', job: null })),
          listen: vi.fn((fn) => {
            own.listeners.push(fn);
            return () => undefined;
          })
        } as unknown as ReviewDeps['jobs']
      });
      const cleanup = own.ctl.mount();
      own.ctl.follow('p');
      await vi.advanceTimersByTimeAsync(0);
      expect(own.project).toHaveBeenCalledTimes(1);

      await vi.advanceTimersByTimeAsync(800);
      expect(catalogCalls).toBe(2);
      expect(own.project).toHaveBeenCalledTimes(1);

      await vi.advanceTimersByTimeAsync(800);
      expect(catalogCalls).toBe(3);
      expect(own.project).toHaveBeenCalledTimes(2);
      expect(own.posts).toEqual([{ kind: 'align', aligner: 'local-http', confirm: { scenes: 0, revision: REVISION } }]);
      cleanup();
    } finally {
      vi.useRealTimers();
    }
  });
});
