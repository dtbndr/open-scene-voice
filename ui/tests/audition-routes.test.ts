// Route & inline-voice integration contracts for quick voice auditioning (WS73 slice C2).
// Every test names its P0/P1 rule or named security criterion per AGENTS.md.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createRawSnippet } from 'svelte';
import { render } from 'svelte/server';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

vi.mock('$app/state', () => ({
  page: {
    url: new URL('http://127.0.0.1/try'),
    params: {}
  }
}));

import { api } from '../src/lib/api/client';
import type { AuditionResponse, Catalog, ProjectDetail } from '../src/lib/api/types';
import { AuditionController } from '../src/lib/audition/controller.svelte';
import { AUDITION_ORDINAL, DEFAULT_SAMPLE_TEXT } from '../src/lib/audition/sample';
import { TryController } from '../src/lib/audition/try.svelte';
import TryPanel from '../src/lib/components/TryPanel.svelte';
import VoiceChoice from '../src/lib/components/VoiceChoice.svelte';
import { Player, type AudioEventName, type AudioLike } from '../src/lib/player.svelte';
import { SHELL_WORDS } from '../src/lib/shell/words';
import { VoiceController } from '../src/lib/voice/controller.svelte';
import { VOICE_WORDS } from '../src/lib/voice/flow';
import { VoiceModel } from '../src/lib/voice/voice.svelte';
import Layout from '../src/routes/+layout.svelte';
import TryPage from '../src/routes/try/+page.svelte';

const UI_SRC = resolve(import.meta.dirname, '..', 'src');

class FakeAudio implements AudioLike {
  currentTime = 0;
  duration = 2.0;
  paused = true;
  readonly #handlers = new Map<AudioEventName, (() => void)[]>();
  constructor(readonly url: string) {}
  addEventListener(type: AudioEventName, listener: () => void): void {
    this.#handlers.set(type, [...(this.#handlers.get(type) ?? []), listener]);
  }
  emit(type: AudioEventName): void {
    for (const listener of this.#handlers.get(type) ?? []) listener();
  }
  play(): Promise<void> {
    this.paused = false;
    this.emit('play');
    return Promise.resolve();
  }
  pause(): void {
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

function sampleCatalog(overrides?: { localInstalled?: boolean; localChecking?: boolean }): Catalog {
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
      }
    }
  };
}

function sampleDetail(id: string): ProjectDetail {
  return {
    id,
    script: {
      exists: true,
      revision: 'rev1',
      scenes: [{ ordinal: 1, title: 'Opening', characters: 42 }]
    },
    audio: { exists: false, settings: null, scenes: [] },
    can: {
      synth: { all: true, rest: false, restart: false },
      pack: false
    }
  } as unknown as ProjectDetail;
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('Try nav link in app shell (WS73 C2)', () => {
  it('P1: +layout.svelte renders Try nav link to /try between Projects and Keys', () => {
    expect(SHELL_WORDS.try).toBe('Try');
    const { body } = render(Layout, { props: { children: createRawSnippet(() => ({ render: () => '' })) } });
    const projectsIdx = body.indexOf('href="/"');
    const tryIdx = body.indexOf('href="/try"');
    const keysIdx = body.indexOf('href="/keys"');
    expect(tryIdx).toBeGreaterThan(-1);
    expect(projectsIdx).toBeLessThan(tryIdx);
    expect(tryIdx).toBeLessThan(keysIdx);
    expect(body).toContain('>Try<');
  });
});

describe('/try page and TryController (WS73 C2)', () => {
  it('P1: /try renders VoicePicker, checking/not-ready /tools status banner, and prefilled AuditionStrip', async () => {
    const pageHtml = render(TryPage).body;
    expect(pageHtml).toContain('>Try<');

    // Checking banner
    vi.spyOn(api, 'catalog').mockResolvedValueOnce(sampleCatalog({ localInstalled: false, localChecking: true }));
    const checkingCtl = new TryController({ jobsBusy: () => false });
    await checkingCtl.load();
    const checkingHtml = render(TryPanel, { props: { ctl: checkingCtl } }).body;
    expect(checkingHtml).toContain(VOICE_WORDS.checkingLocal);
    expect(checkingHtml).toContain('voice-model');
    expect(checkingHtml).toContain(DEFAULT_SAMPLE_TEXT);
    expect(checkingHtml).toContain('Play sample');

    // Local not-ready banner with /tools link
    vi.spyOn(api, 'catalog').mockResolvedValueOnce(sampleCatalog({ localInstalled: false, localChecking: false }));
    const notReadyCtl = new TryController({ jobsBusy: () => false });
    await notReadyCtl.load();
    const notReadyHtml = render(TryPanel, { props: { ctl: notReadyCtl } }).body;
    expect(notReadyHtml).toContain('href="/tools"');
    expect(notReadyHtml).toContain(VOICE_WORDS.openLocalTools);
    expect(notReadyHtml).toContain(DEFAULT_SAMPLE_TEXT);
  });

  it('P1: TryController polls catalog while local tools are checking and stops ordinal 0 (not ordinal > 0) on unmount', async () => {
    vi.useFakeTimers();
    const { player } = fakePlayer();
    const catalogSpy = vi
      .spyOn(api, 'catalog')
      .mockResolvedValueOnce(sampleCatalog({ localInstalled: false, localChecking: true }))
      .mockResolvedValueOnce(sampleCatalog({ localInstalled: true, localChecking: false }));

    const ctl = new TryController({ player, jobsBusy: () => false });
    const unmount = ctl.mount();
    await vi.advanceTimersByTimeAsync(0);
    expect(catalogSpy).toHaveBeenCalledTimes(1);
    expect(ctl.catalog?.providers.local.checking).toBe(true);

    // Poll fires after 750ms and stops once checking is false
    await vi.advanceTimersByTimeAsync(750);
    expect(catalogSpy).toHaveBeenCalledTimes(2);
    expect(ctl.catalog?.providers.local.checking).toBe(false);
    expect(ctl.catalog?.providers.local.installed?.['local-kokoro']).toBe(true);
    await vi.advanceTimersByTimeAsync(1500);
    expect(catalogSpy).toHaveBeenCalledTimes(2);

    // Unmount stops ordinal 0 playback
    player.start(AUDITION_ORDINAL, '/api/audition/sample.wav');
    expect(player.ordinal).toBe(AUDITION_ORDINAL);
    unmount();
    expect(player.ordinal).toBeNull();

    // Unmount does not stop Review scene playback (ordinal > 0)
    const ctl2 = new TryController({ player, jobsBusy: () => false });
    vi.spyOn(api, 'catalog').mockResolvedValueOnce(sampleCatalog());
    const unmount2 = ctl2.mount();
    await vi.advanceTimersByTimeAsync(0);
    player.start(2, '/api/projects/p/audio/002.wav');
    unmount2();
    expect(player.ordinal).toBe(2);
  });
});

describe('Inline Test this voice on /projects/[id]/voice (WS73 C2)', () => {
  it('P1: VoiceChoice renders inline AuditionStrip below Voice/Style and above Next: Generate, and hides it when locked or busy', () => {
    const catalog = sampleCatalog();
    const model = new VoiceModel();
    model.init(catalog, 'all', 'local-kokoro');
    const audition = new AuditionController(() => catalog, () => model, { jobsBusy: () => false });
    audition.setText('Scene one line.');

    const unlockedHtml = render(VoiceChoice, {
      props: {
        catalog,
        model,
        locked: null,
        modes: ['all'],
        cost: { scenes: 1, characters: 42 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined,
        audition
      }
    }).body;

    const voiceLabelIdx = unlockedHtml.indexOf('voice-name');
    const auditionIdx = unlockedHtml.indexOf('Test this voice');
    const generateIdx = unlockedHtml.indexOf('Next: Generate');
    expect(auditionIdx).toBeGreaterThan(voiceLabelIdx);
    expect(auditionIdx).toBeLessThan(generateIdx);
    expect(unlockedHtml).toContain('Scene one line.');

    const lockedHtml = render(VoiceChoice, {
      props: {
        catalog,
        model,
        locked: { model: 'local-kokoro', voice: 'af_heart', instruction: null },
        modes: ['rest', 'restart'],
        cost: { scenes: 1, characters: 42 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined,
        audition
      }
    }).body;
    expect(lockedHtml).not.toContain('Test this voice');

    const busyHtml = render(VoiceChoice, {
      props: {
        catalog,
        model,
        locked: null,
        modes: ['all'],
        cost: { scenes: 1, characters: 42 },
        canPress: false,
        busy: true,
        unavailable: false,
        onpress: () => undefined,
        audition
      }
    }).body;
    expect(busyHtml).not.toContain('Test this voice');
  });

  it('P1 IC2: VoiceController prefills audition from api.script(id), degrades silently on error, and discards late script/audition completions on follow(id) or unmount', async () => {
    let activeId = 'proj-a';
    const { player } = fakePlayer();
    const ctrl = new VoiceController(() => activeId, { player, jobsBusy: () => false });
    expect(ctrl.audition).toBeDefined();

    const catalog = sampleCatalog();
    vi.spyOn(api, 'catalog').mockResolvedValue(catalog);
    vi.spyOn(api, 'project').mockImplementation(async (id) => sampleDetail(id));
    vi.spyOn(api, 'currentJob').mockResolvedValue({ state: 'idle', job: null });

    let resolveScriptA!: (v: { text: string; revision: string }) => void;
    let resolveScriptB!: (v: { text: string; revision: string }) => void;
    vi.spyOn(api, 'script').mockImplementation((id) => {
      if (id === 'proj-a') return new Promise((r) => (resolveScriptA = r));
      if (id === 'proj-b') return new Promise((r) => (resolveScriptB = r));
      return Promise.reject(new Error('unreadable'));
    });

    const unmount = ctrl.mount();
    ctrl.follow('proj-a');
    await Promise.resolve();
    await Promise.resolve();

    // Start an in-flight audition on proj-a
    let resolveAuditionA!: (v: AuditionResponse) => void;
    vi.spyOn(api, 'audition').mockImplementationOnce(() => new Promise((r) => (resolveAuditionA = r)));
    const auditionPromise = ctrl.audition!.play();

    // Switch to proj-b before proj-a's script or audition completes
    activeId = 'proj-b';
    ctrl.follow('proj-b');

    // Late script A and late audition A resolve after switching to proj-b
    resolveScriptA({ text: '## Scene 1\nOld project line.', revision: 'r1' });
    resolveAuditionA({
      ok: true,
      id: 'a'.repeat(32),
      audio_url: `/api/audition/${'a'.repeat(32)}.wav`,
      duration_s: 1.0
    });
    await auditionPromise;
    await Promise.resolve();

    expect(ctrl.audition!.text).toBe(DEFAULT_SAMPLE_TEXT);
    expect(player.ordinal).toBeNull();

    // Now proj-b's script resolves -> prefills Scene 1 body
    resolveScriptB({ text: 'Preamble\n## Intro\nHello from project B.\n## Next\nIgnored.', revision: 'r2' });
    await Promise.resolve();
    await Promise.resolve();
    expect(ctrl.audition!.text).toBe('Hello from project B.');

    // Switching to proj-c whose api.script fails degrades silently to DEFAULT_SAMPLE_TEXT without setting problem
    activeId = 'proj-c';
    ctrl.follow('proj-c');
    await Promise.resolve();
    await Promise.resolve();
    expect(ctrl.problem).toBeNull();
    expect(ctrl.audition!.text).toBe(DEFAULT_SAMPLE_TEXT);

    // Unmount stops ordinal 0 playback without touching ordinal > 0
    player.start(AUDITION_ORDINAL, '/api/audition/clip.wav');
    expect(player.ordinal).toBe(AUDITION_ORDINAL);
    unmount();
    expect(player.ordinal).toBeNull();

    // Voice route wires audition into VoiceChoice
    const voicePageSource = readFileSync(resolve(UI_SRC, 'routes/projects/[id]/voice/+page.svelte'), 'utf8');
    expect(voicePageSource).toContain('audition={ctl.audition}');
  });

  it('P1: unmounting AuditionStrip mid-synthesizing or during confirming/popup resets transient state on remount', async () => {
    const catalog = sampleCatalog();
    const voice = new VoiceModel();
    voice.init(catalog, 'all', 'local-kokoro');
    const { player } = fakePlayer();
    const ctl = new AuditionController(() => catalog, () => voice, { player, jobsBusy: () => false });

    // 1. Unmount during in-flight POST /api/audition ('synthesizing'), then remount
    let unmount = ctl.mount();
    let release!: (v: AuditionResponse) => void;
    vi.spyOn(api, 'audition').mockImplementationOnce(() => new Promise((r) => (release = r)));
    const inFlight = ctl.play();
    expect(ctl.phase).toBe('synthesizing');
    expect(ctl.canPlay).toBe(false);

    unmount();
    release({
      ok: true,
      id: 'b'.repeat(32),
      audio_url: `/api/audition/${'b'.repeat(32)}.wav`,
      duration_s: 1.0
    });
    await inFlight;

    unmount = ctl.mount();
    expect(ctl.phase).toBe('idle');
    expect(ctl.canPlay).toBe(true);
    expect(player.ordinal).toBeNull();

    // 2. Unmount during hosted 'confirming' dialog, then remount -> stale dialog does not reopen
    voice.chooseModel(catalog, 'google/gemini-3.8-flash-tts');
    vi.spyOn(api, 'keys').mockResolvedValueOnce({
      path: '/tmp/keys.env',
      keys: { OPENROUTER_API_KEY: { saved: true } },
      ignored_environment: []
    });
    vi.spyOn(api, 'checkAudition').mockResolvedValue({ ok: true, unsupported_tags: [], pause_requests: 1 });
    await ctl.play();
    expect(ctl.phase).toBe('confirming');
    expect(ctl.confirmSnapshot).not.toBeNull();

    unmount();
    unmount = ctl.mount();
    expect(ctl.phase).toBe('idle');
    expect(ctl.confirmSnapshot).toBeNull();

    // 3. Unmount during hosted 'popup' (missing key), then remount -> stale popup does not reopen
    vi.spyOn(api, 'keys').mockResolvedValueOnce({
      path: '/tmp/keys.env',
      keys: { OPENROUTER_API_KEY: { saved: false } },
      ignored_environment: []
    });
    await ctl.play();
    expect(ctl.phase).toBe('popup');
    expect(ctl.popupMissing).toEqual(['OPENROUTER_API_KEY']);

    unmount();
    unmount = ctl.mount();
    expect(ctl.phase).toBe('idle');
    expect(ctl.popupMissing).toEqual([]);
    unmount();
  });

  it('P1 WS76: local VoiceController.press() skips api.keys() and exposes preparing while api.project() is in flight', async () => {
    const catalog = sampleCatalog();
    const detail = sampleDetail('proj-local');
    const keysSpy = vi.spyOn(api, 'keys');
    let resolveProject!: (v: ProjectDetail) => void;
    vi.spyOn(api, 'project').mockImplementationOnce(() => new Promise((r) => (resolveProject = r)));

    const ctrl = new VoiceController(() => 'proj-local');
    ctrl.catalog = catalog;
    ctrl.detail = detail;
    ctrl.voice.init(catalog, 'all', 'local-kokoro');

    const pending = ctrl.press();
    expect(ctrl.preparing).toBe(true);
    expect(ctrl.canPress).toBe(false);
    expect(keysSpy).not.toHaveBeenCalled();

    resolveProject(detail);
    await pending;
    expect(ctrl.preparing).toBe(false);
    expect(ctrl.phase).toBe('confirming');
    expect(keysSpy).not.toHaveBeenCalled();
  });

  it('P1 WS76: VoiceChoice with inline AuditionStrip keeps Next: Generate as the single orange primary CTA while TryPanel keeps Play sample primary', async () => {
    const catalog = sampleCatalog();
    const model = new VoiceModel();
    model.init(catalog, 'all', 'local-kokoro');
    const audition = new AuditionController(() => catalog, () => model, { jobsBusy: () => false });

    const voiceHtml = render(VoiceChoice, {
      props: {
        catalog,
        model,
        locked: null,
        modes: ['all'],
        cost: { scenes: 1, characters: 42 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined,
        audition
      }
    }).body;
    const stripSection = (html: string) =>
      html.match(/<section[^>]*aria-label="Test this voice"[^>]*>[\s\S]*?<\/section>/)?.[0] ?? '';

    const voiceStrip = stripSection(voiceHtml);
    expect(voiceStrip).toContain('Play sample');
    expect(voiceStrip).not.toContain('preset-filled-primary-500');
    expect(voiceHtml).toMatch(/<button[^>]*preset-filled-primary-500[^>]*>[\s\S]*?Next: Generate/);

    vi.spyOn(api, 'catalog').mockResolvedValueOnce(catalog);
    const tryCtl = new TryController({ jobsBusy: () => false });
    await tryCtl.load();
    const tryHtml = render(TryPanel, { props: { ctl: tryCtl } }).body;
    const tryStrip = stripSection(tryHtml);
    expect([...tryStrip.matchAll(/preset-filled-primary-500/g)]).toHaveLength(1);
  });
});
