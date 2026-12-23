// Quick voice audition contracts (WS73 slice C1).
// Every test names its P0/P1 rule or named security criterion per AGENTS.md.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import { ApiError } from '../src/lib/api/errors';
import type { AuditionCheckResponse, AuditionResponse, Catalog, KeysView } from '../src/lib/api/types';
import { AuditionController } from '../src/lib/audition/controller.svelte';
import { TryController } from '../src/lib/audition/try.svelte';
import { setPendingTryVoice, takePendingTryVoice } from '../src/lib/app.svelte';
import {
  AUDITION_MAX_CHARS,
  AUDITION_ORDINAL,
  DEFAULT_SAMPLE_TEXT,
  auditionConfirmSummary,
  capCodePoints,
  codePointLength,
  extractSceneOneSample
} from '../src/lib/audition/sample';
import AuditionConfirmDialog from '../src/lib/components/AuditionConfirmDialog.svelte';
import AuditionStrip from '../src/lib/components/AuditionStrip.svelte';
import { Player, type AudioEventName, type AudioLike } from '../src/lib/player.svelte';
import { OPENROUTER_CUSTOM_SENTINEL } from '../src/lib/voice/flow';
import { VoiceModel } from '../src/lib/voice/voice.svelte';

const UI_SRC = resolve(import.meta.dirname, '..', 'src');

class FakeAudio implements AudioLike {
  currentTime = 0;
  duration = 2.5;
  paused = true;
  playCount = 0;
  pauseCount = 0;
  readonly #handlers = new Map<AudioEventName, (() => void)[]>();
  constructor(readonly url: string) {}
  addEventListener(type: AudioEventName, listener: () => void): void {
    this.#handlers.set(type, [...(this.#handlers.get(type) ?? []), listener]);
  }
  emit(type: AudioEventName): void {
    for (const listener of this.#handlers.get(type) ?? []) listener();
  }
  play(): Promise<void> {
    this.playCount += 1;
    this.paused = false;
    this.emit('play');
    return Promise.resolve();
  }
  pause(): void {
    this.pauseCount += 1;
    if (this.paused) return;
    this.paused = true;
    this.emit('pause');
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

function fullCatalog(overrides?: {
  localInstalled?: boolean;
  localChecking?: boolean;
}): Catalog {
  return {
    providers: {
      local: {
        id: 'local',
        models: ['local-kokoro'],
        env_names: [],
        voices: null,
        voices_by_model: { 'local-kokoro': ['af_heart', 'af_bella'] },
        default_voices_by_model: { 'local-kokoro': 'af_heart' },
        accepts_instruction: false,
        installed: { 'local-kokoro': overrides?.localInstalled ?? true },
        checking: overrides?.localChecking ?? false
      },
      openrouter: {
        id: 'openrouter',
        models: ['google/gemini-3.8-flash-tts'],
        env_names: ['OPENROUTER_API_KEY'],
        voices: null,
        voices_by_model: { 'google/gemini-3.8-flash-tts': ['Leda', 'Kore'] },
        default_voices_by_model: { 'google/gemini-3.8-flash-tts': 'Leda' },
        accepts_custom_model: true,
        accepts_instruction: true,
        installed: null,
        checking: false
      },
      deepgram: {
        id: 'deepgram',
        models: ['deepgram-aura-2'],
        env_names: ['DEEPGRAM_API_KEY'],
        voices: null,
        accepts_instruction: false,
        installed: null,
        checking: false
      }
    }
  };
}

function keysView(saved: Record<string, boolean>): KeysView {
  return {
    path: '/tmp/keys.env',
    keys: Object.fromEntries(Object.entries(saved).map(([k, v]) => [k, { saved: v }])),
    ignored_environment: []
  };
}

function setup(
  modelId = 'local-kokoro',
  opts: {
    catalog?: Catalog | null;
    jobsBusy?: () => boolean;
  } = {}
) {
  const catalog = opts.catalog === undefined ? fullCatalog() : opts.catalog;
  const voice = new VoiceModel();
  if (catalog) voice.init(catalog, 'all', modelId);
  const { player, made } = fakePlayer();
  const ctl = new AuditionController(() => catalog, () => voice, {
    player,
    jobsBusy: opts.jobsBusy ?? (() => false)
  });
  const unmount = ctl.mount();
  return { catalog, voice, player, made, ctl, unmount };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('api.audition transport (WS73 C1)', () => {
  it('P1: api.audition posts JSON to POST /api/audition with same-origin credentials', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify({ ok: true, id: 'a'.repeat(32), audio_url: `/api/audition/${'a'.repeat(32)}.wav`, duration_s: 1.2 }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' }
      })
    );
    const body = {
      text: 'Hello there.',
      model: 'local-kokoro',
      voice: 'af_heart',
      confirm: { characters: 12, model: 'local-kokoro' }
    };
    const res = await api.audition(body);
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe('/api/audition');
    expect(init?.method).toBe('POST');
    expect(init?.credentials).toBe('same-origin');
    expect(JSON.parse(String(init?.body))).toEqual(body);
    expect(res).toEqual({ ok: true, id: 'a'.repeat(32), audio_url: `/api/audition/${'a'.repeat(32)}.wav`, duration_s: 1.2 });
  });
});

describe('Scene 1 extraction and Unicode code-point cap (WS73 C1)', () => {
  it.each([
    [
      'skips preamble, extracts Scene 1 up to next ## , trims, keeps NOTE:',
      'Working title\nPreamble note\n## Intro\n  NOTE: keep this.\nHello world.  \n## Scene 2\nSecond scene.',
      'NOTE: keep this.\nHello world.'
    ],
    [
      'ignores bare ## without space as not a scene heading',
      '##not-a-heading\n## Opening\nLine one.\n##still-scene-one',
      'Line one.\n##still-scene-one'
    ],
    ['falls back when no ## marker exists', 'Just plain text without heading', DEFAULT_SAMPLE_TEXT],
    ['falls back when Scene 1 body is blank', '## Opening\n   \n## Next\nBody', DEFAULT_SAMPLE_TEXT],
    ['falls back when script is null or empty', null, DEFAULT_SAMPLE_TEXT]
  ])('P1 Scene 1 extraction: %s', (_label, script, expected) => {
    expect(extractSceneOneSample(script)).toBe(expected);
  });

  it('P1 Unicode code-point counting and 1000-code-point cap never split surrogate pairs', () => {
    const emoji = '🎙️'.slice(0, 2); // U+1F399 (1 code point, 2 UTF-16 code units)
    expect(emoji.length).toBe(2);
    expect(codePointLength(emoji)).toBe(1);

    const overCap = emoji.repeat(1005);
    expect(overCap.length).toBe(2010);
    expect(codePointLength(overCap)).toBe(1005);

    const capped = capCodePoints(overCap, AUDITION_MAX_CHARS);
    expect(codePointLength(capped)).toBe(1000);
    expect(capped).toBe(emoji.repeat(1000));

    const extracted = extractSceneOneSample(`## Intro\n${overCap}`);
    expect(codePointLength(extracted)).toBe(1000);
    expect(extracted).toBe(emoji.repeat(1000));
  });
});

describe('Local vs hosted audition flows and paid-call confirmation (WS73 C1)', () => {
  it('P1 local 1-click audition posts immediately without dialog or api.keys() and uses Unicode code-point confirm.characters', async () => {
    const { ctl, made } = setup('local-kokoro');
    const emoji = '\u{1F399}'; // 1 code point, 2 UTF-16 units
    ctl.setText(`Hi ${emoji}!`);
    const keysSpy = vi.spyOn(api, 'keys');
    const auditionSpy = vi.spyOn(api, 'audition').mockResolvedValue({
      ok: true,
      id: '1'.repeat(32),
      audio_url: `/api/audition/${'1'.repeat(32)}.wav`,
      duration_s: 1.0
    });

    await ctl.play();

    expect(keysSpy).not.toHaveBeenCalled();
    expect(ctl.phase).toBe('idle');
    expect(auditionSpy).toHaveBeenCalledTimes(1);
    const req = auditionSpy.mock.calls[0][0];
    expect(req).toEqual({
      text: `Hi ${emoji}!`,
      model: 'local-kokoro',
      voice: 'af_heart',
      confirm: { characters: 5, model: 'local-kokoro' }
    });
    expect('instruction' in req).toBe(false);
    expect(made).toHaveLength(1);
    expect(made[0].url).toBe(`/api/audition/${'1'.repeat(32)}.wav`);
  });

  it('P0 paid call without confirm: hosted model with missing key opens MissingKeyPopup; afterPopup opens confirm dialog and NEVER posts directly', async () => {
    const { ctl } = setup('google/gemini-3.8-flash-tts');
    ctl.setText('Testing hosted voice.');
    vi.spyOn(api, 'keys').mockResolvedValue(keysView({ OPENROUTER_API_KEY: false }));
    vi.spyOn(api, 'checkAudition').mockResolvedValue({ ok: true, unsupported_tags: [], pause_requests: 1 });
    const auditionSpy = vi.spyOn(api, 'audition').mockResolvedValue({
      ok: true,
      id: '2'.repeat(32),
      audio_url: `/api/audition/${'2'.repeat(32)}.wav`,
      duration_s: 1.5
    });

    await ctl.play();
    expect(ctl.phase).toBe('popup');
    expect(ctl.popupMissing).toEqual(['OPENROUTER_API_KEY']);
    expect(auditionSpy).not.toHaveBeenCalled();

    // Saving the key opens AuditionConfirmDialog with a fresh snapshot, never posting directly.
    await ctl.afterPopup();
    expect(ctl.phase).toBe('confirming');
    expect(ctl.confirmSnapshot).toEqual({
      text: 'Testing hosted voice.',
      characters: 21,
      model: 'google/gemini-3.8-flash-tts',
      voice: 'Leda',
      unsupportedTags: [],
      pauseRequests: 1
    });
    expect(auditionSpy).not.toHaveBeenCalled();

    // Positive control: only confirm() posts POST /api/audition.
    await ctl.confirm();
    expect(auditionSpy).toHaveBeenCalledTimes(1);
  });

  it('P0 paid call without confirm: hosted model with saved key opens confirm dialog; dismiss never posts; only confirm posts with trimmed instruction', async () => {
    const { ctl, voice } = setup('google/gemini-3.8-flash-tts');
    ctl.setText('Hosted line.');
    voice.style = '  warm, calm  ';
    vi.spyOn(api, 'keys').mockResolvedValue(keysView({ OPENROUTER_API_KEY: true }));
    vi.spyOn(api, 'checkAudition').mockResolvedValue({ ok: true, unsupported_tags: [], pause_requests: 1 });
    const auditionSpy = vi.spyOn(api, 'audition').mockResolvedValue({
      ok: true,
      id: '3'.repeat(32),
      audio_url: `/api/audition/${'3'.repeat(32)}.wav`,
      duration_s: 1.4
    });

    await ctl.play();
    expect(ctl.phase).toBe('confirming');
    expect(auditionSpy).not.toHaveBeenCalled();

    ctl.dismissConfirm();
    expect(ctl.phase).toBe('idle');
    expect(ctl.confirmSnapshot).toBeNull();
    expect(auditionSpy).not.toHaveBeenCalled();

    await ctl.play();
    expect(ctl.phase).toBe('confirming');
    await ctl.confirm();
    expect(auditionSpy).toHaveBeenCalledTimes(1);
    expect(auditionSpy.mock.calls[0][0]).toEqual({
      text: 'Hosted line.',
      model: 'google/gemini-3.8-flash-tts',
      voice: 'Leda',
      instruction: 'warm, calm',
      confirm: { characters: 12, model: 'google/gemini-3.8-flash-tts' }
    });
  });

  it('P0 paid call without confirm: AuditionConfirmDialog renders summary, quota warning, Back initialFocusEl, and Play sample button', () => {
    const catalog = fullCatalog();
    expect(auditionConfirmSummary(42, 'google/gemini-3.8-flash-tts', catalog)).toContain('42');
    expect(auditionConfirmSummary(42, 'google/gemini-3.8-flash-tts', catalog)).toContain('Gemini 3.8 Flash');

    const { body } = render(AuditionConfirmDialog, {
      props: {
        open: true,
        characters: 42,
        model: 'google/gemini-3.8-flash-tts',
        catalog,
        onconfirm: () => {},
        ondismiss: () => {}
      }
    });
    expect(body).toContain('42');
    expect(body).toContain('Gemini 3.8 Flash');
    expect(body).toContain('This uses your provider quota.');
    expect(body).toContain('Back');
    expect(body).toContain('Play sample');

    const source = readFileSync(resolve(UI_SRC, 'lib/components/AuditionConfirmDialog.svelte'), 'utf8');
    expect(source).toContain('initialFocusEl={() => back ?? null}');
    expect(source).toContain('onOpenChange');
  });
});

describe('IC1 replay & fresh-clip playback, IC2 lifecycle, and shared player (WS73 C1)', () => {
  it('P1 IC1: pause clip A -> change voice -> synthesize clip B loads B via player.start(0, urlB) and matching replay makes zero additional POST', async () => {
    const { ctl, voice, player, made } = setup('local-kokoro');
    ctl.setText('Clip text.');
    const urlA = `/api/audition/${'a'.repeat(32)}.wav`;
    const urlB = `/api/audition/${'b'.repeat(32)}.wav`;
    const auditionSpy = vi
      .spyOn(api, 'audition')
      .mockResolvedValueOnce({ ok: true, id: 'a'.repeat(32), audio_url: urlA, duration_s: 1.0 })
      .mockResolvedValueOnce({ ok: true, id: 'b'.repeat(32), audio_url: urlB, duration_s: 1.1 });

    // 1. Synthesize clip A
    await ctl.play();
    expect(auditionSpy).toHaveBeenCalledTimes(1);
    expect(made).toHaveLength(1);
    expect(made[0].url).toBe(urlA);
    expect(player.ordinal).toBe(AUDITION_ORDINAL);
    expect(player.playing).toBe(true);

    // 2. Matching replay toggles pause (zero POST)
    await ctl.play();
    expect(auditionSpy).toHaveBeenCalledTimes(1);
    expect(player.ordinal).toBe(AUDITION_ORDINAL);
    expect(player.playing).toBe(false);

    // 3. Change voice -> clears lastAudioUrl -> next play synthesizes B and calls player.start(0, urlB)
    voice.geminiVoice = 'af_bella';
    expect(ctl.lastAudioUrl).toBeNull();
    await ctl.play();
    expect(auditionSpy).toHaveBeenCalledTimes(2);
    expect(made).toHaveLength(2);
    expect(made[1].url).toBe(urlB);
    expect(player.ordinal).toBe(AUDITION_ORDINAL);
    expect(player.playing).toBe(true);

    // 4. Matching replay of B pauses and resumes without any additional POST
    await ctl.play();
    expect(player.playing).toBe(false);
    await ctl.play();
    expect(player.playing).toBe(true);
    expect(auditionSpy).toHaveBeenCalledTimes(2);
    expect(made).toHaveLength(2);
  });

  it('P1 IC2: late api.audition response resolving after unmount never calls player.start(0, ...) or mutates state', async () => {
    // Positive control: when mounted, resolution starts playback.
    const mounted = setup('local-kokoro');
    mounted.ctl.setText('Mounted line.');
    vi.spyOn(api, 'audition').mockResolvedValueOnce({
      ok: true,
      id: 'c'.repeat(32),
      audio_url: `/api/audition/${'c'.repeat(32)}.wav`,
      duration_s: 1.0
    });
    await mounted.ctl.play();
    expect(mounted.made).toHaveLength(1);
    mounted.unmount();

    // Guard check: unmount while in-flight -> late resolution is ignored.
    const { ctl, player, made, unmount } = setup('local-kokoro');
    ctl.setText('Stale line.');
    let resolveLate!: (value: AuditionResponse) => void;
    vi.spyOn(api, 'audition').mockImplementationOnce(
      () =>
        new Promise<AuditionResponse>((resolve) => {
          resolveLate = resolve;
        })
    );

    const pending = ctl.play();
    expect(ctl.phase).toBe('synthesizing');
    unmount();

    resolveLate({ ok: true, id: 'd'.repeat(32), audio_url: `/api/audition/${'d'.repeat(32)}.wav`, duration_s: 1.0 });
    await pending;

    expect(made).toHaveLength(0);
    expect(player.ordinal).toBeNull();
    expect(ctl.lastAudioUrl).toBeNull();
  });

  it('P1 shared player: starting audition stops any playing scene; unmount stops only when player.ordinal === 0', async () => {
    const { ctl, player, made, unmount } = setup('local-kokoro');
    player.start(2, '/api/projects/demo/audio/002.wav');
    expect(player.ordinal).toBe(2);
    expect(player.playing).toBe(true);

    vi.spyOn(api, 'audition').mockResolvedValueOnce({
      ok: true,
      id: 'e'.repeat(32),
      audio_url: `/api/audition/${'e'.repeat(32)}.wav`,
      duration_s: 1.0
    });
    await ctl.play();
    expect(made[0].paused).toBe(true); // scene 2 stopped
    expect(player.ordinal).toBe(0);
    expect(player.playing).toBe(true);

    // Unmount while ordinal 0 is active stops playback.
    unmount();
    expect(player.ordinal).toBeNull();
    expect(player.playing).toBe(false);

    // Unmount while a scene (ordinal 3) is active leaves scene 3 playing.
    const second = setup('local-kokoro');
    second.player.start(3, '/api/projects/demo/audio/003.wav');
    second.unmount();
    expect(second.player.ordinal).toBe(3);
    expect(second.player.playing).toBe(true);
  });
});

describe('Play button gating, error routing, and AuditionStrip rendering (WS73 C1)', () => {
  it('P1 play button gating disables Play for each invalid/busy equivalence class and enables when valid', async () => {
    // Positive control: valid local model is playable.
    const base = setup('local-kokoro');
    base.ctl.setText('Ready to speak.');
    expect(base.ctl.canPlay).toBe(true);

    // Checking local tools
    const checking = setup('local-kokoro', { catalog: fullCatalog({ localChecking: true }) });
    expect(checking.ctl.canPlay).toBe(false);

    // Local model not ready
    const notReady = setup('local-kokoro', { catalog: fullCatalog({ localInstalled: false }) });
    expect(notReady.ctl.canPlay).toBe(false);

    // Invalid custom OpenRouter model
    const customOr = setup(OPENROUTER_CUSTOM_SENTINEL);
    customOr.voice.customOpenRouterModel = 'not-a-valid-slug';
    customOr.voice.setFreeFormVoice('openrouter', 'alloy');
    expect(customOr.ctl.canPlay).toBe(false);

    // Invalid Deepgram voice
    const deepgram = setup('deepgram-aura-2');
    deepgram.voice.setFreeFormVoice('deepgram-aura-2', 'bad-voice');
    expect(deepgram.ctl.canPlay).toBe(false);

    // Empty voice
    const emptyVoice = setup('deepgram-aura-2');
    emptyVoice.voice.setFreeFormVoice('deepgram-aura-2', '   ');
    expect(emptyVoice.ctl.canPlay).toBe(false);

    // Blank text
    base.ctl.setText('   \n  ');
    expect(base.ctl.canPlay).toBe(false);

    // Over 1000 Unicode code points
    base.ctl.setText('a'.repeat(1001));
    expect(base.ctl.canPlay).toBe(false);

    // jobs.active busy
    const busyJobs = setup('local-kokoro', { jobsBusy: () => true });
    expect(busyJobs.ctl.canPlay).toBe(false);

    // In-flight audition request
    const inFlight = setup('local-kokoro');
    let release!: (v: AuditionResponse) => void;
    vi.spyOn(api, 'audition').mockImplementationOnce(() => new Promise((r) => (release = r)));
    const p = inFlight.ctl.play();
    expect(inFlight.ctl.canPlay).toBe(false);
    release({ ok: true, id: 'f'.repeat(32), audio_url: `/api/audition/${'f'.repeat(32)}.wav`, duration_s: 1.0 });
    await p;
    expect(inFlight.ctl.canPlay).toBe(true);
  });

  it('P1 error routing: missing_key -> MissingKeyPopup; bad_key -> voiceFailureView with checkDetails; 409 busy -> notice', async () => {
    const { ctl } = setup('google/gemini-3.8-flash-tts');
    vi.spyOn(api, 'keys').mockResolvedValue(keysView({ OPENROUTER_API_KEY: true }));
    vi.spyOn(api, 'checkAudition').mockResolvedValue({ ok: true, unsupported_tags: [], pause_requests: 1 });

    // 1. missing_key routes to MissingKeyPopup
    vi.spyOn(api, 'audition').mockResolvedValueOnce({
      ok: false,
      failure: { kind: 'missing_key', message: 'Key missing', status: null }
    });
    await ctl.play();
    await ctl.confirm();
    expect(ctl.phase).toBe('popup');
    expect(ctl.popupMissing).toEqual(['OPENROUTER_API_KEY']);

    // 2. bad_key routes to voiceFailureView with checkDetails
    ctl.dismissPopup();
    vi.spyOn(api, 'audition').mockResolvedValueOnce({
      ok: false,
      failure: { kind: 'bad_key', message: 'Unauthorized', status: 401 }
    });
    await ctl.play();
    await ctl.confirm();
    expect(ctl.phase).toBe('failed');
    expect(ctl.failureView?.buttons).toContain('checkDetails');
    expect(ctl.failedProvider).toBe('openrouter');

    // 3. HTTP 409 busy sets notice and returns to idle
    ctl.dismissFailure();
    vi.spyOn(api, 'audition').mockRejectedValueOnce(new ApiError(409, 'busy', 'SceneVoice is busy testing a voice.'));
    await ctl.play();
    await ctl.confirm();
    expect(ctl.phase).toBe('idle');
    expect(ctl.notice).toBe('SceneVoice is busy testing a voice.');
  });

  it('P1 AuditionStrip renders textarea, code-point counter, Play sample button, and owns modal components', () => {
    const { ctl, catalog } = setup('local-kokoro');
    ctl.setText('Hello sample.');
    const { body } = render(AuditionStrip, { props: { ctl, catalog } });
    expect(body).toContain('Hello sample.');
    expect(body).toContain('13 / 1,000');
    expect(body).toContain('Play sample');

    const source = readFileSync(resolve(UI_SRC, 'lib/components/AuditionStrip.svelte'), 'utf8');
    expect(source).toContain('MissingKeyPopup');
    expect(source).toContain('AuditionConfirmDialog');
    expect(source).toContain('VoiceFailureView');
  });

  it('P1 IC1: editing text or changing voice mid-playback switches isPlaying to false (Play sample) while keeping Stop visible', async () => {
    const { ctl, catalog, voice, player } = setup('local-kokoro');
    ctl.setText('Clip A text.');
    vi.spyOn(api, 'audition').mockResolvedValueOnce({
      ok: true,
      id: '9'.repeat(32),
      audio_url: `/api/audition/${'9'.repeat(32)}.wav`,
      duration_s: 1.5
    });

    await ctl.play();
    expect(player.ordinal).toBe(AUDITION_ORDINAL);
    expect(player.playing).toBe(true);
    expect(ctl.isPlaying).toBe(true);
    expect(ctl.isLoaded).toBe(true);
    const playingHtml = render(AuditionStrip, { props: { ctl, catalog } }).body;
    expect(playingHtml).toContain('Pause');
    expect(playingHtml).toContain('Stop');

    // Editing text mid-playback invalidates lastAudioUrl -> primary button switches to Play sample, Stop stays visible.
    ctl.setText('Clip B text.');
    expect(ctl.lastAudioUrl).toBeNull();
    expect(ctl.isPlaying).toBe(false);
    expect(ctl.isLoaded).toBe(true);
    const editedHtml = render(AuditionStrip, { props: { ctl, catalog } }).body;
    expect(editedHtml).toContain('Play sample');
    expect(editedHtml).not.toContain('>Pause<');
    expect(editedHtml).toContain('Stop');

    // Same when changing voice mid-playback.
    vi.spyOn(api, 'audition').mockResolvedValueOnce({
      ok: true,
      id: '8'.repeat(32),
      audio_url: `/api/audition/${'8'.repeat(32)}.wav`,
      duration_s: 1.5
    });
    await ctl.play();
    expect(ctl.isPlaying).toBe(true);
    voice.geminiVoice = 'af_bella';
    expect(ctl.lastAudioUrl).toBeNull();
    expect(ctl.isPlaying).toBe(false);
    expect(ctl.isLoaded).toBe(true);
  });

  it('P1 WS76: hosted play() aborts if model switches to local while api.keys() is in flight, and audio onerror clears cached clip', async () => {
    const { ctl, catalog, voice, made } = setup('google/gemini-3.8-flash-tts');
    let resolveKeys!: (v: { path: string; keys: Record<string, { saved: boolean }>; ignored_environment: string[] }) => void;
    vi.spyOn(api, 'keys').mockImplementationOnce(() => new Promise((r) => (resolveKeys = r)));
    vi.spyOn(api, 'checkAudition').mockResolvedValueOnce({ ok: true, unsupported_tags: [], pause_requests: 1 });

    const pending = ctl.play();
    expect(ctl.checkingKeys).toBe(true);
    expect(ctl.busy).toBe(true);
    voice.chooseModel(catalog!, 'local-kokoro');
    resolveKeys({ path: '/tmp/keys.env', keys: { OPENROUTER_API_KEY: { saved: true } }, ignored_environment: [] });
    await pending;
    expect(ctl.checkingKeys).toBe(false);
    expect(ctl.phase).toBe('idle');
    expect(ctl.confirmSnapshot).toBeNull();

    // Audio onerror clears cached clip so next play re-synthesizes
    vi.spyOn(api, 'audition').mockResolvedValueOnce({
      ok: true,
      id: '7'.repeat(32),
      audio_url: `/api/audition/${'7'.repeat(32)}.wav`,
      duration_s: 1.0
    });
    await ctl.play();
    expect(ctl.lastAudioUrl).not.toBeNull();
    made[0].emit('error');
    expect(ctl.lastAudioUrl).toBeNull();
  });
});

describe('TryController pendingTryVoice handoff (WS79 slice D)', () => {
  function handoffCatalog(over: {
    pocketReady?: boolean;
    customReady?: boolean;
    customCloning?: boolean;
    httpReady?: boolean;
    custom_voices?: Catalog['custom_voices'];
  } = {}): Catalog {
    return {
      providers: {
        local: {
          id: 'local',
          models: ['local-kokoro', 'local-pocket', 'local-custom'],
          env_names: [],
          voices: [],
          accepts_instruction: false,
          installed: {
            'local-kokoro': true,
            'local-pocket': over.pocketReady ?? false,
            'local-custom': over.customReady ?? false
          },
          voices_by_model: {
            'local-kokoro': ['af_heart'],
            'local-pocket': ['custom:narrator'],
            'local-custom': over.customCloning ? ['custom:narrator'] : ['speaker_a']
          },
          default_voices_by_model: { 'local-kokoro': 'af_heart' },
          cloning_by_model: {
            'local-pocket': 'only',
            ...(over.customCloning ? { 'local-custom': 'only' as const } : {})
          }
        },
        local_http: {
          id: 'local_http',
          models: ['local-http'],
          env_names: [],
          voices: null,
          accepts_instruction: true,
          installed: { 'local-http': over.httpReady ?? false },
          cloning_by_model: { 'local-http': 'both' }
        }
      },
      custom_voices: over.custom_voices ?? [
        { slug: 'other', name: 'Other', source: 'upload', duration_s: 4.0 },
        { slug: 'narrator', name: 'Warm Narrator', source: 'upload', duration_s: 6.2 }
      ]
    };
  }

  it.each([
    [
      'tier 1: ready local-pocket wins',
      { pocketReady: true, customReady: true, customCloning: true, httpReady: true },
      'local-pocket',
      'preset'
    ],
    [
      'tier 2: ready cloning local-custom wins when pocket is not ready',
      { pocketReady: false, customReady: true, customCloning: true, httpReady: true },
      'local-custom',
      'preset'
    ],
    [
      'tier 3: ready local-http wins when pocket is not ready and local-custom does not clone',
      { pocketReady: false, customReady: true, customCloning: false, httpReady: true },
      'local-http',
      'clone'
    ],
    [
      'tier 4: falls back to local-http in clone mode when no cloning model is ready (never hidden local-pocket)',
      { pocketReady: false, customReady: false, customCloning: false, httpReady: false },
      'local-http',
      'clone'
    ]
  ])('P1 TryController.load selects cloning model in priority order (%s)', async (_label, opts, expectedModel, expectedHttpMode) => {
    setPendingTryVoice('narrator');
    vi.spyOn(api, 'catalog').mockResolvedValueOnce(handoffCatalog(opts));
    const ctl = new TryController();
    await ctl.load();

    expect(ctl.voice.modelId).toBe(expectedModel);
    expect(ctl.voice.customVoiceSlug).toBe('narrator');
    expect(ctl.voice.localHttpMode).toBe(expectedHttpMode);
    expect(ctl.voice.voiceFor(ctl.catalog!)).toBe('custom:narrator');
    expect(takePendingTryVoice()).toBeNull();
  });

  it('P1 TryController.load does not consume pendingTryVoice when mount is aborted before api.catalog resolves', async () => {
    setPendingTryVoice('narrator');
    let resolveCat!: (c: Catalog) => void;
    vi.spyOn(api, 'catalog').mockImplementationOnce(() => new Promise<Catalog>((r) => (resolveCat = r)));

    const ctl = new TryController();
    const stop = ctl.mount();
    stop(); // aborts mount before catalog resolves
    resolveCat(handoffCatalog({ pocketReady: true }));
    await Promise.resolve();
    await Promise.resolve();

    // Handoff is still intact for the next mount.
    expect(takePendingTryVoice()).toBe('narrator');
  });
});

describe('Hosted audition check-before-confirm and markup warnings (M22 WS4 C2)', () => {
  it('P0 paid call without confirm: hosted play() calls api.checkAudition in parallel with api.keys() and freezes warnings into confirmSnapshot; local play() skips checkAudition', async () => {
    // Hosted path: calls checkAudition in parallel with keys() and freezes warnings into confirmSnapshot.
    const { ctl } = setup('google/gemini-3.8-flash-tts');
    ctl.setText('{{whisper}}Quiet{{/whisper}} {{pause:1s}} hello.');
    vi.spyOn(api, 'keys').mockResolvedValueOnce(keysView({ OPENROUTER_API_KEY: true }));
    const checkSpy = vi.spyOn(api, 'checkAudition').mockResolvedValueOnce({
      ok: true,
      unsupported_tags: ['whisper'],
      pause_requests: 2
    });
    const auditionSpy = vi.spyOn(api, 'audition');

    await ctl.play();
    expect(checkSpy).toHaveBeenCalledWith({
      text: '{{whisper}}Quiet{{/whisper}} {{pause:1s}} hello.',
      model: 'google/gemini-3.8-flash-tts'
    });
    expect(ctl.phase).toBe('confirming');
    expect(ctl.confirmSnapshot?.unsupportedTags).toEqual(['whisper']);
    expect(ctl.confirmSnapshot?.pauseRequests).toBe(2);
    expect(auditionSpy).not.toHaveBeenCalled();

    // Local path: 1-click without calling checkAudition.
    checkSpy.mockClear();
    const local = setup('local-kokoro');
    local.ctl.setText('Local sample.');
    vi.spyOn(api, 'audition').mockResolvedValueOnce({
      ok: true,
      id: 'a'.repeat(32),
      audio_url: `/api/audition/${'a'.repeat(32)}.wav`,
      duration_s: 1.0
    });
    await local.ctl.play();
    expect(checkSpy).not.toHaveBeenCalled();
  });

  it('P1 hosted play() blocks invalid markup inline before MissingKeyPopup or AuditionConfirmDialog even when keys are missing', async () => {
    const { ctl } = setup('google/gemini-3.8-flash-tts');
    ctl.setText('Bad {{bogus}} tag.');
    vi.spyOn(api, 'keys').mockResolvedValueOnce(keysView({ OPENROUTER_API_KEY: false }));
    vi.spyOn(api, 'checkAudition').mockResolvedValueOnce({
      ok: false,
      message: "Unknown tag '{{bogus}}'"
    });

    await ctl.play();
    expect(ctl.phase).toBe('idle');
    expect(ctl.notice).toBe("Unknown tag '{{bogus}}'");
    expect(ctl.popupMissing).toEqual([]);
    expect(ctl.confirmSnapshot).toBeNull();
    expect(ctl.checkingKeys).toBe(false);
  });

  it('P1 hosted play() surfaces api.checkAudition network/API errors as inline notice in idle', async () => {
    const { ctl } = setup('google/gemini-3.8-flash-tts');
    ctl.setText('Hello world.');
    vi.spyOn(api, 'keys').mockResolvedValueOnce(keysView({ OPENROUTER_API_KEY: true }));
    vi.spyOn(api, 'checkAudition').mockRejectedValueOnce(new ApiError(500, 'internal_error', 'Check service down.'));

    await ctl.play();
    expect(ctl.phase).toBe('idle');
    expect(ctl.notice).toBe('Check service down.');
    expect(ctl.confirmSnapshot).toBeNull();
    expect(ctl.checkingKeys).toBe(false);
  });

  it('P1 hosted play() aborts opening confirm dialog when text changes while api.checkAudition is in flight', async () => {
    const { ctl } = setup('google/gemini-3.8-flash-tts');
    ctl.setText('Original line.');
    vi.spyOn(api, 'keys').mockResolvedValueOnce(keysView({ OPENROUTER_API_KEY: true }));
    let resolveCheck: ((v: AuditionCheckResponse) => void) | undefined;
    const checkSpy = vi.spyOn(api, 'checkAudition').mockImplementationOnce(() => new Promise((r) => (resolveCheck = r)));

    const pending = ctl.play();
    expect(ctl.checkingKeys).toBe(true);
    expect(checkSpy).toHaveBeenCalledTimes(1);
    ctl.setText('Edited mid-flight.');
    resolveCheck?.({ ok: true, unsupported_tags: [], pause_requests: 1 });
    await pending;

    expect(ctl.checkingKeys).toBe(false);
    expect(ctl.phase).toBe('idle');
    expect(ctl.confirmSnapshot).toBeNull();
  });

  it('P1 afterPopup() transitions to idle + checkingKeys before awaiting api.checkAudition, freezes warnings into confirmSnapshot, and never posts directly', async () => {
    const { ctl } = setup('google/gemini-3.8-flash-tts');
    ctl.setText('{{sigh}} Hello {{pause:1s}} world.');
    vi.spyOn(api, 'keys').mockResolvedValueOnce(keysView({ OPENROUTER_API_KEY: false }));
    vi.spyOn(api, 'checkAudition').mockResolvedValueOnce({ ok: true, unsupported_tags: [], pause_requests: 1 });
    const auditionSpy = vi.spyOn(api, 'audition');

    await ctl.play();
    expect(ctl.phase).toBe('popup');

    let resolveCheck!: (v: AuditionCheckResponse) => void;
    vi.spyOn(api, 'checkAudition').mockImplementationOnce(() => new Promise((r) => (resolveCheck = r)));
    const pending = ctl.afterPopup();

    // Immediately closes MissingKeyPopup and marks button busy while checking.
    expect(ctl.phase).toBe('idle');
    expect(ctl.checkingKeys).toBe(true);
    expect(ctl.canPlay).toBe(false);

    resolveCheck({ ok: true, unsupported_tags: ['sigh'], pause_requests: 3 });
    await pending;

    expect(ctl.checkingKeys).toBe(false);
    expect(ctl.phase).toBe('confirming');
    expect(ctl.confirmSnapshot?.unsupportedTags).toEqual(['sigh']);
    expect(ctl.confirmSnapshot?.pauseRequests).toBe(3);
    expect(auditionSpy).not.toHaveBeenCalled();
  });

  it('P1 afterPopup() blocks invalid markup inline, surfaces checkAudition errors, and aborts on mid-flight edit or stale visit', async () => {
    // 1. Invalid markup
    const invalid = setup('google/gemini-3.8-flash-tts');
    invalid.ctl.setText('Broken {{whisper}}');
    vi.spyOn(api, 'checkAudition').mockResolvedValueOnce({ ok: false, message: 'Unclosed span {{whisper}}' });
    await invalid.ctl.afterPopup();
    expect(invalid.ctl.phase).toBe('idle');
    expect(invalid.ctl.notice).toBe('Unclosed span {{whisper}}');
    expect(invalid.ctl.confirmSnapshot).toBeNull();

    // 2. Network/API error
    const errored = setup('google/gemini-3.8-flash-tts');
    errored.ctl.setText('Hello.');
    vi.spyOn(api, 'checkAudition').mockRejectedValueOnce(new ApiError(503, 'internal_error', 'Check unavailable.'));
    await errored.ctl.afterPopup();
    expect(errored.ctl.phase).toBe('idle');
    expect(errored.ctl.notice).toBe('Check unavailable.');
    expect(errored.ctl.confirmSnapshot).toBeNull();

    // 3. Mid-flight edit guard
    const edited = setup('google/gemini-3.8-flash-tts');
    edited.ctl.setText('Before edit.');
    let resolveEdited!: (v: AuditionCheckResponse) => void;
    vi.spyOn(api, 'checkAudition').mockImplementationOnce(() => new Promise((r) => (resolveEdited = r)));
    const pendingEdit = edited.ctl.afterPopup();
    edited.ctl.setText('After edit.');
    resolveEdited({ ok: true, unsupported_tags: [], pause_requests: 1 });
    await pendingEdit;
    expect(edited.ctl.phase).toBe('idle');
    expect(edited.ctl.confirmSnapshot).toBeNull();
    expect(edited.ctl.checkingKeys).toBe(false);

    // 4. Stale visit (unmount during check)
    const stale = setup('google/gemini-3.8-flash-tts');
    stale.ctl.setText('Stale check.');
    let resolveStale!: (v: AuditionCheckResponse) => void;
    vi.spyOn(api, 'checkAudition').mockImplementationOnce(() => new Promise((r) => (resolveStale = r)));
    const pendingStale = stale.ctl.afterPopup();
    stale.unmount();
    resolveStale({ ok: true, unsupported_tags: ['whisper'], pause_requests: 2 });
    await pendingStale;
    expect(stale.ctl.phase).toBe('idle');
    expect(stale.ctl.confirmSnapshot).toBeNull();
  });

  it('P1 AuditionConfirmDialog displays frozen unsupported-tag and pause-split warnings and nothing extra when clean', () => {
    const catalog = fullCatalog();
    const warned = render(AuditionConfirmDialog, {
      props: {
        open: true,
        characters: 50,
        model: 'google/gemini-3.8-flash-tts',
        catalog,
        unsupportedTags: ['whisper', 'sigh'],
        pauseRequests: 3,
        onconfirm: () => {},
        ondismiss: () => {}
      }
    }).body;
    expect(warned).toContain('preset-tonal-warning');
    expect(warned).toContain('{{whisper}}, {{sigh}}');
    expect(warned).toContain('Pauses in this sample');
    expect(warned).toContain('3 hosted requests');
    expect(warned).not.toContain('in this scene');

    const clean = render(AuditionConfirmDialog, {
      props: {
        open: true,
        characters: 50,
        model: 'google/gemini-3.8-flash-tts',
        catalog,
        unsupportedTags: [],
        pauseRequests: 1,
        onconfirm: () => {},
        ondismiss: () => {}
      }
    }).body;
    expect(clean).not.toContain('preset-tonal-warning');
  });

  it('P1 AuditionStrip renders notice with preset-tonal-error and clears notice on model or text change', async () => {
    const { ctl, catalog, voice } = setup('google/gemini-3.8-flash-tts');
    ctl.setText('{{unknown}} hello');
    vi.spyOn(api, 'keys').mockResolvedValue(keysView({ OPENROUTER_API_KEY: true }));
    vi.spyOn(api, 'checkAudition').mockResolvedValue({
      ok: false,
      message: "Unknown or malformed markup tag '{{unknown}}'"
    });

    await ctl.play();
    expect(ctl.notice).toBe("Unknown or malformed markup tag '{{unknown}}'");

    const rendered = render(AuditionStrip, { props: { ctl, catalog } }).body;
    expect(rendered).toContain('preset-tonal-error');
    expect(rendered).toContain('role="alert"');
    expect(rendered).toContain("Unknown or malformed markup tag '{{unknown}}'");

    // Switching model immediately clears notice; syncSignature permanently clears it.
    voice.chooseModel(catalog!, 'local-kokoro');
    expect(ctl.notice).toBeNull();
    ctl.syncSignature();
    voice.chooseModel(catalog!, 'google/gemini-3.8-flash-tts');
    expect(ctl.notice).toBeNull();

    // Triggering error again and editing text permanently clears notice even if reverted.
    await ctl.play();
    expect(ctl.notice).toBe("Unknown or malformed markup tag '{{unknown}}'");
    ctl.setText('Fixed text.');
    expect(ctl.notice).toBeNull();
    ctl.setText('{{unknown}} hello');
    expect(ctl.notice).toBeNull();
  });
});

describe('Markup-safe Scene 1 audition sampling (M22 WS4 C2)', () => {
  it('P1 extractSceneOneSample preserves valid markup verbatim when <= 1000 code points', () => {
    const body = '{{whisper}}Quiet intro{{/whisper}} {{pause:500ms}} {{sigh}} Hello \\{{world\\}}.';
    expect(extractSceneOneSample(`## Scene 1\n${body}`)).toBe(body);
  });

  it('P1 extractSceneOneSample closes open Tier 2 delivery span within 1000 code points and never closes point cues', () => {
    // Open Tier 2 delivery span crossing 1000 code points -> closed with {{/whisper}} within 1000 code points.
    const longSpan = `{{whisper}}${'a'.repeat(1020)}{{/whisper}}`;
    const sampleSpan = extractSceneOneSample(`## Scene 1\n${longSpan}`);
    expect(codePointLength(sampleSpan)).toBeLessThanOrEqual(AUDITION_MAX_CHARS);
    expect(sampleSpan.startsWith('{{whisper}}')).toBe(true);
    expect(sampleSpan.endsWith('{{/whisper}}')).toBe(true);

    // Point cues {{sigh}} and {{pause:1s}} are never treated as open spans.
    const longCues = `{{sigh}} {{pause:1s}} ${'b'.repeat(1020)}`;
    const sampleCues = extractSceneOneSample(`## Scene 1\n${longCues}`);
    expect(codePointLength(sampleCues)).toBeLessThanOrEqual(AUDITION_MAX_CHARS);
    expect(sampleCues).not.toContain('{{/sigh}}');
    expect(sampleCues).not.toContain('{{/pause:1s}}');
  });

  it('P1 extractSceneOneSample never splits inside tags or escapes at the 1000-code-point boundary', () => {
    // Tag straddling boundary
    const tagBoundary = `${'a'.repeat(996)}{{sigh}} tail`;
    const fromTag = extractSceneOneSample(`## Scene 1\n${tagBoundary}`);
    expect(codePointLength(fromTag)).toBeLessThanOrEqual(AUDITION_MAX_CHARS);
    expect(fromTag).toBe('a'.repeat(996));

    // Escapes \{{ and \}} straddling boundary
    const escOpen = `${'a'.repeat(998)}\\{{literal\\}} tail`;
    const fromEscOpen = extractSceneOneSample(`## Scene 1\n${escOpen}`);
    expect(codePointLength(fromEscOpen)).toBeLessThanOrEqual(AUDITION_MAX_CHARS);
    expect(fromEscOpen).toBe('a'.repeat(998));

    const escClose = `${'a'.repeat(998)}\\}} tail`;
    const fromEscClose = extractSceneOneSample(`## Scene 1\n${escClose}`);
    expect(codePointLength(fromEscClose)).toBeLessThanOrEqual(AUDITION_MAX_CHARS);
    expect(fromEscClose).toBe('a'.repeat(998));
  });

  it('P1 extractSceneOneSample rolls back open Tier 2 span when empty/cue-only or over budget, and falls back on zero speakable text', () => {
    // Open span right at boundary with no room for speakable text + {{/whisper}} -> rolls back to before {{whisper}}.
    const tightSpan = `${'a'.repeat(985)} {{whisper}}hello world{{/whisper}}`;
    const fromTight = extractSceneOneSample(`## Scene 1\n${tightSpan}`);
    expect(codePointLength(fromTight)).toBeLessThanOrEqual(AUDITION_MAX_CHARS);
    expect(fromTight).toBe('a'.repeat(985));

    // Open span containing only pauses/cues inside the budget -> rolls back to before {{slow}}.
    const cueOnlySpan = `Intro. {{slow}}${'{{pause:1s}}'.repeat(90)} finally text{{/slow}}`;
    const fromCueOnly = extractSceneOneSample(`## Scene 1\n${cueOnlySpan}`);
    expect(codePointLength(fromCueOnly)).toBeLessThanOrEqual(AUDITION_MAX_CHARS);
    expect(fromCueOnly).toBe('Intro.');

    // >1000 chars of leading pauses/cues with zero speakable text in prefix -> returns fallback.
    const allCuesPrefix = `${'{{pause:1s}} '.repeat(90)}Actual text after 1000 chars.`;
    expect(extractSceneOneSample(`## Scene 1\n${allCuesPrefix}`)).toBe(DEFAULT_SAMPLE_TEXT);
  });

  it('P1 extractSceneOneSample trims trailing backslashes before closing an open Tier 2 span and rolls back backslash-only spans', () => {
    // 11 (`{{whisper}}`) + 976 (`a`) + 1 (`\`) = 988; closing `{{/whisper}}` is 12 -> 1000 exactly without trim.
    const singleSlash = `{{whisper}}${'a'.repeat(976)}\\tail{{/whisper}}`;
    const fromSingle = extractSceneOneSample(`## Scene 1\n${singleSlash}`);
    expect(codePointLength(fromSingle)).toBeLessThanOrEqual(AUDITION_MAX_CHARS);
    expect(fromSingle).toBe(`{{whisper}}${'a'.repeat(976)}{{/whisper}}`);
    expect(fromSingle).not.toContain('\\{{/whisper}}');

    // Multiple trailing backslashes are all trimmed before closing the span.
    const multiSlash = `{{whisper}}${'a'.repeat(975)}\\\\tail{{/whisper}}`;
    const fromMulti = extractSceneOneSample(`## Scene 1\n${multiSlash}`);
    expect(codePointLength(fromMulti)).toBeLessThanOrEqual(AUDITION_MAX_CHARS);
    expect(fromMulti).toBe(`{{whisper}}${'a'.repeat(975)}{{/whisper}}`);
    expect(fromMulti).not.toContain('\\{{/whisper}}');

    // Open span whose only remaining interior characters are backslashes rolls back before the opener.
    const slashOnlySpan = `${'a'.repeat(975)} {{whisper}}\\\\tail{{/whisper}}`;
    const fromSlashOnly = extractSceneOneSample(`## Scene 1\n${slashOnlySpan}`);
    expect(codePointLength(fromSlashOnly)).toBeLessThanOrEqual(AUDITION_MAX_CHARS);
    expect(fromSlashOnly).toBe('a'.repeat(975));
  });
});
