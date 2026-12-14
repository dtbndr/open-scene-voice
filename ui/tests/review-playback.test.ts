// WS58 slice C: the shared player, Review's play-through (rule 18) and the line highlight. A fake audio element stands in for
// the browser's; no provider call. Each test names the P1 rule it pins.
import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import type { CurrentJob, ProjectDetail, ScenesTimings } from '../src/lib/api/types';
import ReviewScene from '../src/lib/components/ReviewScene.svelte';
import { emptyView } from '../src/lib/jobs/reduce';
import { Player, type AudioEventName, type AudioLike } from '../src/lib/player.svelte';
import { litLine, nextVoiced } from '../src/lib/voice/highlight';
import { ReviewPlayback } from '../src/lib/voice/review-playback.svelte';
import { formatClock, lineBadge } from '../src/lib/voice/review';
import { ReviewController, type ReviewDeps } from '../src/lib/voice/review.svelte';

class FakeAudio implements AudioLike {
  currentTime = 0;
  duration = Number.NaN;
  paused = true;
  rejectPlay = false;
  readonly #handlers = new Map<AudioEventName, (() => void)[]>();
  constructor(readonly url: string) {}
  addEventListener(type: AudioEventName, listener: () => void): void {
    this.#handlers.set(type, [...(this.#handlers.get(type) ?? []), listener]);
  }
  emit(type: AudioEventName): void {
    for (const listener of this.#handlers.get(type) ?? []) listener();
  }
  play(): Promise<void> {
    if (this.rejectPlay) return Promise.reject(new Error('NotAllowedError'));
    this.paused = false;
    this.emit('play');
    return Promise.resolve();
  }
  pause(): void {
    if (this.paused) return;
    this.paused = true;
    this.emit('pause');
  }
  /** The audio reaches its end: the browser pauses it, then fires `ended`. */
  finish(): void {
    this.paused = true;
    this.emit('pause');
    this.emit('ended');
  }
}

function fakePlayer() {
  const made: FakeAudio[] = [];
  const player = new Player((url) => {
    const audio = new FakeAudio(url);
    made.push(audio);
    return audio;
  });
  return { player, made };
}

const flush = () => new Promise<void>((resolve) => setTimeout(resolve, 0));

describe('lit line (the highlight rule)', () => {
  const lines = [{ start_ms: 1000 }, { start_ms: null }, { start_ms: 3000 }, { start_ms: 5000 }];
  // P1: the previous timed line stays lit until the next TIMED line starts; the last timed line until the audio ends; a null
  // line is never lit; nothing is lit before the first start.
  it.each([
    ['before the first start', lines, 500, null],
    ['inside a timed line', lines, 1500, 0],
    ['exactly at a start', lines, 3000, 2],
    ['across a null line the previous timed line stays lit', lines, 2500, 0],
    ['after the last start', lines, 9000, 3],
    ['a scene with no lines', [], 1000, null]
  ] as const)('P1 lit line: %s', (_name, given, ms, expected) => {
    expect(litLine(given, ms)).toBe(expected);
  });
});

describe('Review play-through (rule 18)', () => {
  const SCENES = [
    { ordinal: 1, voiced: true },
    { ordinal: 2, voiced: false },
    { ordinal: 3, voiced: true },
    { ordinal: 4, voiced: true }
  ];
  function setup(scenes = SCENES) {
    const { player, made } = fakePlayer();
    const shown: number[] = [];
    const stale = vi.fn();
    const playback = new ReviewPlayback({ player, scenes: () => scenes, urlFor: (ordinal) => `/a/${ordinal}`, show: (ordinal) => shown.push(ordinal), stale });
    return { player, made, shown, stale, playback };
  }

  it('P1 nextVoiced skips unvoiced scenes and ends after the last voiced one', () => {
    expect(nextVoiced(SCENES, 1)).toBe(3);
    expect(nextVoiced(SCENES, 4)).toBeNull();
  });

  it('P1 chain: on ended the next VOICED scene plays and shows, skipping unvoiced ones', () => {
    const { made, shown, playback } = setup();
    playback.select(1);
    expect(made.map((audio) => audio.url)).toEqual(['/a/1']); // the list select plays at once
    made[0].finish();
    expect(made.map((audio) => audio.url)).toEqual(['/a/1', '/a/3']);
    expect(made[1].paused).toBe(false);
    expect(shown).toEqual([1, 3]);
  });

  it('P1 chain: nothing plays after the last voiced scene', () => {
    const { player, made, playback } = setup();
    playback.select(4);
    made[0].finish();
    expect(made).toHaveLength(1);
    expect(player.ordinal).toBeNull();
    expect(player.playing).toBe(false);
  });

  it('P1 chain: a chain advance does not halt the chain, a user change stops the current audio', () => {
    const { made, playback } = setup();
    playback.select(1);
    made[0].finish(); // advance to 3
    made[1].finish(); // the chain is still alive: on to 4
    expect(made.map((audio) => audio.url)).toEqual(['/a/1', '/a/3', '/a/4']);
    playback.select(1); // user change: the audio of 4 stops
    expect(made[2].paused).toBe(true);
    expect(made[3].url).toBe('/a/1');
  });

  it('P1 chain: a list select mid-chain restarts the chain from the chosen scene', () => {
    const { made, playback } = setup();
    playback.select(1);
    made[0].finish(); // 3 is playing
    playback.select(3);
    expect(made[1].paused).toBe(true);
    made[2].finish(); // restarted from 3: 4 follows
    expect(made[3].url).toBe('/a/4');
  });

  it.each([
    ['pause', (ctx: ReturnType<typeof setup>) => ctx.player.pause()],
    ['stop', (ctx: ReturnType<typeof setup>) => ctx.player.stop()],
    ['Prev or Next (halt)', (ctx: ReturnType<typeof setup>) => ctx.playback.halt()]
  ])('P1 chain: %s halts it, and a late ended plays nothing more', (_name, halt) => {
    const ctx = setup();
    ctx.playback.select(1);
    halt(ctx);
    expect(ctx.made[0].paused).toBe(true);
    ctx.made[0].emit('ended');
    expect(ctx.made).toHaveLength(1);
    expect(ctx.shown).toEqual([1]);
  });

  it('P1 truthful toggle: a refused play() leaves the player not playing, an audio error says the scene is stale', async () => {
    const { player, made, stale, playback } = setup();
    const refuse = new Player((url) => {
      const audio = new FakeAudio(url);
      audio.rejectPlay = true;
      return audio;
    });
    refuse.start(1, '/a/1');
    await flush();
    expect(refuse.playing).toBe(false);
    expect(refuse.ordinal).toBeNull();
    playback.select(1);
    made[0].emit('error');
    expect(stale).toHaveBeenCalledTimes(1);
    expect(player.ordinal).toBeNull();
  });
});

describe('shared player on Voice', () => {
  // P1: one audio plays at a time; Voice never chains to a later scene; Pause pauses and Play resumes the same audio.
  it('P1 one audio at a time, no chaining, pause then resume', () => {
    const { player, made } = fakePlayer();
    player.toggle(1, '/a/1');
    player.toggle(2, '/a/2');
    expect(made[0].paused).toBe(true);
    expect(player.ordinal).toBe(2);
    expect(player.playing).toBe(true);
    player.toggle(2, '/a/2'); // Pause
    expect(player.playing).toBe(false);
    player.toggle(2, '/a/2'); // Play again: the same audio resumes
    expect(made).toHaveLength(2);
    expect(player.playing).toBe(true);
    made[1].finish();
    expect(made).toHaveLength(2); // Voice never plays the next scene
    expect(player.playing).toBe(false);
  });
});

// The controller: timings are fetched on load and again whenever line_markers changes; Review's list select plays, Prev/Next
// and a redo halt.
function detailOf(state: 'stale' | 'fresh', stale: number[]): ProjectDetail {
  return {
    script: { revision: 'r', scenes: [{ ordinal: 1, characters: 5 }, { ordinal: 2, characters: 5 }, { ordinal: 3, characters: 5 }], total_characters: 15 },
    audio: {
      scenes: [
        { ordinal: 1, voiced: true, sha256: 'a' },
        { ordinal: 2, voiced: false, sha256: null },
        { ordinal: 3, voiced: true, sha256: 'c' }
      ],
      extra_ordinals: [],
      record: null,
      settings: { model: 'local-http' }
    },
    can: { align: false, synth_scene: true, pack: true },
    line_markers: { state, stale_scenes: stale, listen_scenes: 0, audio_seconds: null, hosted_price_usd_per_second: null },
    aligner_ready: true
  } as unknown as ProjectDetail;
}

function controller(first: ScenesTimings) {
  const state = { detail: detailOf('stale', [1]), timings: first };
  const project = vi.fn(async () => state.detail);
  const timings = vi.fn(async () => state.timings);
  const deps = {
    api: { project, timings, catalog: async () => ({ providers: {} }), keys: vi.fn(), startJob: vi.fn(), cancelJob: vi.fn(), getJobByRun: vi.fn() },
    jobs: {
      active: false,
      view: { ...emptyView, current: { state: 'idle', job: null } as CurrentJob },
      counts: null,
      refresh: async () => ({ state: 'idle', job: null }),
      listen: () => () => undefined
    }
  } as unknown as ReviewDeps;
  const { player, made } = fakePlayer();
  const ctl = new ReviewController(() => 'p', deps, player);
  return { ctl, state, project, timings, made, player };
}

const LINES = [
  { text: 'One.', start_ms: 0 },
  { text: 'Two.', start_ms: null },
  { text: 'Three.', start_ms: 2000 }
];

describe('Review highlight wiring', () => {
  // P1 (the highlight family): timings are fetched on load, fetched again only when line_markers changes (an align end or a
  // redo end), a scene absent from the answer has no lines and no highlight, and the lit line follows the playing scene.
  it('P1 highlight: fetched on load, re-fetched when line_markers changes, absent scene has no highlight, lit follows playback', async () => {
    const { ctl, state, project, timings, made } = controller({ scenes: [{ ordinal: 1, lines: LINES }] });
    ctl.follow('p');
    await vi.waitFor(() => expect(timings).toHaveBeenCalledTimes(1));
    await flush();
    expect(ctl.timings.lines).toEqual(LINES); // scene 1
    ctl.select(1);
    made[0].currentTime = 2.5;
    made[0].emit('timeupdate');
    expect(ctl.timings.lit).toBe(2);
    ctl.goto(3);
    expect(ctl.timings.lines).toBeNull(); // scene 3 is not in the answer: today's text, no highlight
    expect(ctl.timings.lit).toBeNull();

    await ctl.staleAudio(); // a re-read with the same line_markers does not fetch again
    expect(project).toHaveBeenCalledTimes(2);
    expect(timings).toHaveBeenCalledTimes(1);

    state.detail = detailOf('stale', [1, 3]); // a redo made scene 3 stale: the route drops it
    state.timings = { scenes: [] };
    await ctl.staleAudio();
    await vi.waitFor(() => expect(timings).toHaveBeenCalledTimes(2));
    await flush();
    ctl.goto(1);
    expect(ctl.timings.lines).toBeNull();
  });

  // P1 highlight must not lie: an own align that ends done on markers that were already fresh leaves line_markers unchanged
  // (the key `fresh|`), yet the stored timings are new, so the end re-reads them.
  it('P1 highlight: an own align end on already-fresh markers re-reads the timings', async () => {
    const { ctl, state, timings } = controller({ scenes: [{ ordinal: 1, lines: LINES }] });
    state.detail = detailOf('fresh', []);
    ctl.follow('p');
    await vi.waitFor(() => expect(timings).toHaveBeenCalledTimes(1));
    await flush();
    const moved = [{ text: 'One.', start_ms: 700 }];
    state.timings = { scenes: [{ ordinal: 1, lines: moved }] };
    const RUN = 'a'.repeat(32);
    const ended = { state: 'done', job: { kind: 'align', project: 'p', scene: null, started: true, finished: true, completed: true, run: RUN } } as unknown as CurrentJob;
    ctl.align.held.accept('p', 'p', { ...ended, state: 'running' } as CurrentJob);
    ctl.align.phase = 'running';
    await ctl.align.observe(ended);
    await vi.waitFor(() => expect(timings).toHaveBeenCalledTimes(2));
    await flush();
    expect(ctl.timings.lines).toEqual(moved);
  });

  // P1 (rule 18 at the controller): the list select plays at once; Prev/Next and a redo of the scene halt the audio.
  it('P1 play-through wiring: list select plays, goto halts, a redo (audioNonce) halts', async () => {
    const { ctl, made } = controller({ scenes: [] });
    ctl.follow('p');
    await vi.waitFor(() => expect(ctl.detail).not.toBeNull());
    ctl.select(1);
    expect(made[0].url).toContain('/audio/001.wav');
    expect(made[0].paused).toBe(false);
    ctl.goto(3);
    expect(made[0].paused).toBe(true);
    expect(ctl.scene).toBe(3);
    expect(made).toHaveLength(1); // no autoplay
    ctl.select(3);
    expect(made[1].paused).toBe(false);
    await ctl.staleAudio();
    expect(made[1].paused).toBe(true);
    made[1].emit('ended');
    expect(made).toHaveLength(2);
  });

  it('P1 WS76: nextScene stays silent before any play, autoplays next voiced scene after play, and halts on unvoiced scenes', async () => {
    const { ctl, made } = controller({ scenes: [] });
    ctl.follow('p');
    await vi.waitFor(() => expect(ctl.detail).not.toBeNull());

    // Before any play: moving to scene 2 -> 3 stays silent even though scene 3 is voiced
    ctl.nextScene();
    expect(ctl.scene).toBe(2);
    ctl.nextScene();
    expect(ctl.scene).toBe(3);
    expect(made).toHaveLength(0);

    // Go back to scene 1 and play via toggle: nextScene onto unvoiced scene 2 halts without autoplay
    ctl.goto(1);
    ctl.toggle(1);
    expect(made).toHaveLength(1);
    expect(made[0].paused).toBe(false);
    ctl.nextScene();
    expect(ctl.scene).toBe(2);
    expect(made[0].paused).toBe(true);
    expect(made).toHaveLength(1);

    // Next scene onto voiced scene 3 autoplays because user has already played in this visit
    ctl.nextScene();
    expect(ctl.scene).toBe(3);
    expect(made).toHaveLength(2);
    expect(made[1].url).toContain('/audio/003.wav');
    expect(made[1].paused).toBe(false);
  });
});

describe('the badge beside a line', () => {
  it('P1 (the user sees which marker may be late or missing): no marker, first word not heard, or none', () => {
    expect(lineBadge({ start_ms: null, first_word_unheard: true })).toBe('no marker');
    expect(lineBadge({ start_ms: 300, first_word_unheard: true })).toBe('first word not heard');
    expect(lineBadge({ start_ms: 300 })).toBeNull();
  });

  it('P1 WS76: formatClock clamps non-finite/negative values to 0:00 and formats M:SS', () => {
    expect(formatClock(-500)).toBe('0:00');
    expect(formatClock(Number.NaN)).toBe('0:00');
    expect(formatClock(0)).toBe('0:00');
    expect(formatClock(5900)).toBe('0:05');
    expect(formatClock(65000)).toBe('1:05');
  });

  it('P1 WS76: ReviewScene shows 0:00 / M:SS duration before playback when duration_ms is known', () => {
    const html = render(ReviewScene, {
      props: {
        ordinal: 1,
        entry: { ordinal: 1, voiced: true, sha256: 'a', duration_ms: 14000, recorded: true, wav_matches_record: true, text_matches: true, voiced_text: 'Hello.' },
        settings: { model: 'local-kokoro', voice: 'af_heart' },
        nonce: 0,
        scenes: [{ ordinal: 1, state: 'unmarked' }],
        hasPrevious: false,
        hasNext: false,
        redo: 'ready',
        approved: false,
        playing: false,
        position: 3000,
        duration: 14000,
        loaded: false,
        lines: null,
        lit: null,
        ontoggle: () => undefined,
        onseek: () => undefined,
        onselect: () => undefined,
        onprevious: () => undefined,
        onnext: () => undefined,
        onredo: () => undefined,
        onapprove: () => undefined
      }
    }).body;
    expect(html).toContain('0:00 / 0:14');
    expect(html).not.toContain('0:00 / —');
    expect(html).not.toContain('0:03 / 0:14');
  });
});
