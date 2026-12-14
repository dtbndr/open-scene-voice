// Deepgram TTS and 3-row Keys contracts (WS72 slice C).
// Each test names its P0/P1 rule or named security criterion.
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import { KEY_NAMES, type Catalog, type ProjectDetail } from '../src/lib/api/types';
import KeysDialog from '../src/lib/components/KeysDialog.svelte';
import KeysPanel from '../src/lib/components/KeysPanel.svelte';
import MissingKeyPopup from '../src/lib/components/MissingKeyPopup.svelte';
import VoiceChoice from '../src/lib/components/VoiceChoice.svelte';
import VoiceConfirmDialog from '../src/lib/components/VoiceConfirmDialog.svelte';
import VoiceDoneCard from '../src/lib/components/VoiceDoneCard.svelte';
import VoiceFailureView from '../src/lib/components/VoiceFailureView.svelte';
import { KEY_LABELS, KeysModel, SEND_ORDER } from '../src/lib/keys.svelte';
import { VoiceController } from '../src/lib/voice/controller.svelte';
import { FAILURE_WORDS, keysDialogProvider, providerName, voiceFailureView } from '../src/lib/voice/failure';
import {
  MODEL_LABELS,
  PROGRESS_WORDS,
  SHORT_LABELS,
  freeFormKey,
  freeFormVoiceField,
  isValidDeepgramVoice,
  modelLabel,
  radioModels
} from '../src/lib/voice/flow';
import { REVIEW_WORDS, runWords, settingsLine } from '../src/lib/voice/review';
import { ReviewController } from '../src/lib/voice/review.svelte';
import { VoiceModel } from '../src/lib/voice/voice.svelte';

const UI_SRC = resolve(import.meta.dirname, '..', 'src');

function deepgramCatalog(): Catalog {
  return {
    providers: {
      openrouter: {
        id: 'openrouter',
        models: ['google/gemini-3.8-flash-tts'],
        env_names: ['OPENROUTER_API_KEY'],
        voices: null,
        voices_by_model: { 'google/gemini-3.8-flash-tts': ['Kore', 'Leda'] },
        default_voices_by_model: { 'google/gemini-3.8-flash-tts': 'Leda' },
        accepts_custom_model: true,
        accepts_instruction: true,
        installed: null,
        checking: false
      },
      deepgram: {
        id: 'deepgram',
        models: ['deepgram-aura-2', 'deepgram-flux'],
        env_names: ['DEEPGRAM_API_KEY'],
        voices: null,
        accepts_custom_model: false,
        accepts_instruction: false,
        installed: null,
        checking: false
      },
      elevenlabs: {
        id: 'elevenlabs',
        models: ['eleven_v4'],
        env_names: ['ELEVENLABS_API_KEY'],
        voices: null,
        accepts_custom_model: false,
        accepts_instruction: false,
        installed: null,
        checking: false
      }
    }
  };
}

function projectDetail(overrides: Partial<ProjectDetail> = {}): ProjectDetail {
  return {
    script: {
      present: true,
      ok: true,
      revision: 'rev-dg-1',
      scenes: [
        { ordinal: 1, title: 'Intro', characters: 50 },
        { ordinal: 2, title: 'Outro', characters: 70 }
      ],
      total_characters: 120
    },
    audio: { scenes: [], extra_ordinals: [], record: null, settings: null },
    can: {
      synth: { all: true, rest: false, restart: false },
      synth_scene: false,
      align: false,
      beats: false,
      beats_redo: false,
      pack: false
    },
    ...overrides
  };
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('Keys & dialogs for Deepgram TTS (WS72 slice C)', () => {
  it('P0 key-leak / P1: KEY_NAMES, SEND_ORDER, and KEY_LABELS include DEEPGRAM_API_KEY with Deepgram (Voice) label', () => {
    expect(KEY_NAMES).toContain('DEEPGRAM_API_KEY');
    expect(SEND_ORDER).toContain('DEEPGRAM_API_KEY');
    expect(KEY_LABELS.DEEPGRAM_API_KEY).toBe('Deepgram (Voice)');
  });

  it('P1: Keys page wires 3 key rows (OpenRouter, Deepgram, ElevenLabs) and a Deepgram bullet under Which do I need?', () => {
    const routeSource = readFileSync(resolve(UI_SRC, 'routes/keys/+page.svelte'), 'utf8');
    expect(routeSource).toContain('<KeysPanel');
    const model = new KeysModel();
    model.loaded = true;
    const html = render(KeysPanel, {
      props: { model, showContinue: false, anyDraft: false }
    }).body;
    const openRouterIdx = html.indexOf(KEY_LABELS.OPENROUTER_API_KEY);
    const deepgramIdx = html.indexOf(KEY_LABELS.DEEPGRAM_API_KEY);
    const elevenIdx = html.indexOf(KEY_LABELS.ELEVENLABS_API_KEY);
    expect(openRouterIdx).toBeGreaterThan(-1);
    expect(deepgramIdx).toBeGreaterThan(openRouterIdx);
    expect(elevenIdx).toBeGreaterThan(deepgramIdx);
    expect(html).toContain('Deepgram voices need the Deepgram key.');
  });

  it('P0 key-leak / P1: MissingKeyPopup renders Deepgram title for DEEPGRAM_API_KEY and labels it Deepgram key', () => {
    const html = render(MissingKeyPopup, {
      props: {
        missing: ['DEEPGRAM_API_KEY'],
        onsaved: () => undefined,
        oncancel: () => undefined
      }
    }).body;
    expect(html).toContain('This needs your Deepgram key');

    const source = readFileSync(resolve(UI_SRC, 'lib/components/MissingKeyPopup.svelte'), 'utf8');
    expect(source).toContain("DEEPGRAM_API_KEY: 'Deepgram key'");
  });

  it('P1: KeysDialog accepts provider="deepgram" and renders the DEEPGRAM_API_KEY row for deepgram', () => {
    const html = render(KeysDialog, {
      props: { open: true, provider: 'deepgram' }
    }).body;
    expect(html).toContain('Keys');

    const source = readFileSync(resolve(UI_SRC, 'lib/components/KeysDialog.svelte'), 'utf8');
    expect(source).toContain("provider === 'deepgram'");
    expect(source).toContain('name="DEEPGRAM_API_KEY"');
  });
});

describe('Deepgram failure copy and Review integration (WS72 slice C)', () => {
  it('P1: providerName, keysDialogProvider, and voiceFailureView map Deepgram bad_key, provider_down, and quota copy', () => {
    const cat = deepgramCatalog();
    expect(providerName(cat.providers.deepgram)).toBe('deepgram');
    expect(keysDialogProvider('deepgram')).toBe('deepgram');
    expect(FAILURE_WORDS.deepgramBadKey).toBe(
      'Deepgram did not accept your key. Check that you pasted all of it.'
    );

    const badKey = voiceFailureView({ kind: 'bad_key', status: 401, message: '' }, 'deepgram');
    expect(badKey.text).toBe('Deepgram did not accept your key. Check that you pasted all of it.');
    expect(badKey.buttons).toEqual(['checkDetails', 'tryAgain']);

    const down = voiceFailureView({ kind: 'provider_down', status: 503, message: '' }, 'deepgram');
    expect(down.text).toContain('Deepgram did not answer.');
    expect(down.buttons).toEqual(['tryAgain', 'back']);

    const quota = voiceFailureView({ kind: 'quota', status: 402, message: '' }, 'deepgram');
    expect(quota.text).toContain('Your Deepgram allowance is used up.');
    expect(quota.buttons).toEqual(['tryAgain']);

    const rendered = render(VoiceFailureView, {
      props: {
        failure: badKey,
        provider: 'deepgram',
        ontryagain: () => undefined,
        onback: () => undefined
      }
    }).body;
    expect(rendered).toContain('Deepgram did not accept your key.');
    expect(rendered).toContain('Check my details');
  });

  it('P1: ReviewController failedProvider resolves to deepgram for Deepgram-voiced projects', () => {
    const cat = deepgramCatalog();
    const ctrl = new ReviewController(() => 'proj-dg');
    ctrl.catalog = cat;
    ctrl.detail = projectDetail({
      audio: {
        scenes: [{ ordinal: 1, voiced: true, recorded: true, wav_matches_record: true, text_matches: true }],
        extra_ordinals: [],
        record: null,
        settings: { model: 'deepgram-flux', voice: 'flux-haley-en' }
      }
    });
    expect(ctrl.failedProvider).toBe('deepgram');
  });
});

describe('Deepgram Voice selection, validation, and confirmation gate (WS72 slice C)', () => {
  it('P1: MODEL_LABELS, SHORT_LABELS, radioModels, settingsLine, VoiceDoneCard, and runWords support deepgram-aura-2 and deepgram-flux', () => {
    const cat = deepgramCatalog();
    expect(MODEL_LABELS['deepgram-aura-2']).toBe('Deepgram Aura-2 (Deepgram key)');
    expect(MODEL_LABELS['deepgram-flux']).toBe('Deepgram Flux (Deepgram key)');
    expect(SHORT_LABELS['deepgram-aura-2']).toBe('Deepgram Aura-2');
    expect(SHORT_LABELS['deepgram-flux']).toBe('Deepgram Flux');

    const radios = radioModels(cat);
    expect(radios).toContainEqual({ id: 'deepgram-aura-2', label: 'Deepgram Aura-2 (Deepgram key)' });
    expect(radios).toContainEqual({ id: 'deepgram-flux', label: 'Deepgram Flux (Deepgram key)' });
    expect(modelLabel(cat, 'deepgram-aura-2', true)).toBe('Deepgram Aura-2');
    expect(modelLabel(cat, 'deepgram-flux', true)).toBe('Deepgram Flux');
    expect(settingsLine({ voice: 'aura-2-thalia-en', model: 'deepgram-aura-2' }, cat)).toBe(
      'Voice: aura-2-thalia-en, Deepgram Aura-2'
    );
    expect(settingsLine({ voice: 'flux-haley-en', model: 'deepgram-flux' }, cat)).toBe(
      'Voice: flux-haley-en, Deepgram Flux'
    );

    const card = render(VoiceDoneCard, {
      props: {
        settings: { voice: 'aura-2-thalia-en', model: 'deepgram-aura-2' },
        catalog: cat,
        voiced: 2,
        reviewHref: '/projects/p/review'
      }
    }).body;
    expect(card).toContain('Deepgram Aura-2');
    expect(card).toContain('aura-2-thalia-en');

    for (const model of ['deepgram-aura-2', 'deepgram-flux']) {
      expect(runWords(cat, model)).toEqual({
        free: false,
        cancelNote: PROGRESS_WORDS.cancelNote,
        confirmQuota: REVIEW_WORDS.confirmQuota,
        stopped: REVIEW_WORDS.stopped
      });
    }
  });

  it('P1: freeFormVoiceField and freeFormKey provide model-specific placeholders/hints and per-model keys for Deepgram while keeping backward compatibility', () => {
    const aura = freeFormVoiceField('deepgram', 'deepgram-aura-2');
    expect(aura.placeholder).toBe('e.g. aura-2-thalia-en');
    expect(aura.hint.length).toBeGreaterThan(0);

    const flux = freeFormVoiceField('deepgram', 'deepgram-flux');
    expect(flux.placeholder).toBe('e.g. flux-haley-en');
    expect(flux.hint.length).toBeGreaterThan(0);
    expect(flux.hint).not.toBe(aura.hint);

    // Backward compatibility when called with only specId
    expect(freeFormVoiceField('elevenlabs')).toEqual({
      label: 'Voice ID',
      hint: 'Paste the voice ID from your ElevenLabs account.'
    });

    expect(freeFormKey('deepgram', 'deepgram-aura-2')).toBe('deepgram-aura-2');
    expect(freeFormKey('deepgram', 'deepgram-flux')).toBe('deepgram-flux');
    expect(freeFormKey('elevenlabs', 'eleven_v4')).toBe('elevenlabs');
  });

  it.each([
    ['valid aura-2 slug', 'deepgram-aura-2', 'aura-2-thalia-en', true],
    ['valid flux slug with dot/underscore', 'deepgram-flux', 'flux-haley_v1.en', true],
    ['wrong prefix (aura-2 on flux)', 'deepgram-flux', 'aura-2-thalia-en', false],
    ['wrong prefix (flux on aura-2)', 'deepgram-aura-2', 'flux-haley-en', false],
    ['bare prefix without suffix', 'deepgram-aura-2', 'aura-2-', false],
    ['bad leading char after prefix', 'deepgram-flux', 'flux--haley', false],
    ['disallowed whitespace', 'deepgram-aura-2', 'aura-2-thalia en', false],
    ['unknown model', 'eleven_v4', 'aura-2-thalia-en', false]
  ])('P1 isValidDeepgramVoice (%s)', (_label, modelId, voice, expected) => {
    expect(isValidDeepgramVoice(modelId, voice)).toBe(expected);
  });

  it('P1: VoiceModel and VoiceChoice isolate per-model Deepgram voices, render model placeholders, and hide Delivery style', () => {
    const cat = deepgramCatalog();
    const model = new VoiceModel();
    model.init(cat, 'all', 'deepgram-aura-2');
    model.setFreeFormVoice(freeFormKey('deepgram', 'deepgram-aura-2'), 'aura-2-thalia-en');
    expect(model.voiceFor(cat)).toBe('aura-2-thalia-en');

    const auraHtml = render(VoiceChoice, {
      props: {
        catalog: cat,
        model,
        locked: null,
        modes: ['all'],
        cost: { scenes: 2, characters: 120 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined
      }
    }).body;
    expect(auraHtml).toContain('placeholder="e.g. aura-2-thalia-en"');
    expect(auraHtml).toContain('value="aura-2-thalia-en"');
    expect(auraHtml).not.toContain('id="voice-style"');
    expect(auraHtml).toContain('Voicing uses your provider quota.');

    // Switch to deepgram-flux: must NOT carry aura-2-thalia-en over
    model.chooseModel(cat, 'deepgram-flux');
    expect(model.voiceFor(cat)).toBe('');

    model.setFreeFormVoice(freeFormKey('deepgram', 'deepgram-flux'), 'flux-haley-en');
    expect(model.voiceFor(cat)).toBe('flux-haley-en');

    const fluxHtml = render(VoiceChoice, {
      props: {
        catalog: cat,
        model,
        locked: null,
        modes: ['all'],
        cost: { scenes: 2, characters: 120 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined
      }
    }).body;
    expect(fluxHtml).toContain('placeholder="e.g. flux-haley-en"');
    expect(fluxHtml).toContain('value="flux-haley-en"');
    expect(fluxHtml).not.toContain('id="voice-style"');

    // Switch back to deepgram-aura-2: original typed voice is preserved
    model.chooseModel(cat, 'deepgram-aura-2');
    expect(model.voiceFor(cat)).toBe('aura-2-thalia-en');
  });

  it('P1: VoiceController gates voiceReady/canPress on isValidDeepgramVoice and short-circuits when locked', () => {
    const cat = deepgramCatalog();
    const ctrl = new VoiceController(() => 'proj-dg');
    ctrl.catalog = cat;
    ctrl.detail = projectDetail();
    ctrl.voice.init(cat, 'all', 'deepgram-aura-2');

    expect(ctrl.voiceReady).toBe(false);
    expect(ctrl.canPress).toBe(false);

    // Wrong prefix for aura-2
    ctrl.voice.setFreeFormVoice('deepgram-aura-2', 'flux-haley-en');
    expect(ctrl.voiceReady).toBe(false);
    expect(ctrl.canPress).toBe(false);

    // Valid aura-2 slug
    ctrl.voice.setFreeFormVoice('deepgram-aura-2', 'aura-2-thalia-en');
    expect(ctrl.voiceReady).toBe(true);
    expect(ctrl.canPress).toBe(true);

    // Switching to flux resets readiness until a valid flux-* slug is typed
    ctrl.voice.chooseModel(cat, 'deepgram-flux');
    expect(ctrl.voiceReady).toBe(false);
    expect(ctrl.canPress).toBe(false);

    ctrl.voice.setFreeFormVoice('deepgram-flux', 'flux-haley-en');
    expect(ctrl.voiceReady).toBe(true);
    expect(ctrl.canPress).toBe(true);

    // Locked (Voice the rest) short-circuits even when picker input is cleared
    ctrl.voice.setFreeFormVoice('deepgram-flux', '');
    ctrl.detail = projectDetail({
      audio: {
        scenes: [{ ordinal: 1, voiced: true, recorded: true, wav_matches_record: true, text_matches: true }],
        extra_ordinals: [],
        record: null,
        settings: { model: 'deepgram-flux', voice: 'flux-haley-en' }
      },
      can: {
        synth: { all: false, rest: true, restart: true },
        synth_scene: true,
        align: false,
        beats: false,
        beats_redo: false,
        pack: false
      }
    });
    ctrl.voice.mode = 'rest';
    expect(ctrl.voiceReady).toBe(true);
    expect(ctrl.canPress).toBe(true);
  });

  it('P0 paid call without confirm: Deepgram generation requires missing-key popup / confirmation before POST /jobs and omits instruction', async () => {
    const cat = deepgramCatalog();
    const detail = projectDetail();
    const startSpy = vi.spyOn(api, 'startJob').mockResolvedValue({
      state: 'running',
      job: {
        kind: 'synth',
        mode: 'all',
        project: 'proj-dg',
        scene: null,
        started: true,
        finished: false,
        completed: false,
        total: 2,
        scenes_done: 0,
        failure: null,
        notice: null,
        run: 'run-dg-1'
      }
    });
    vi.spyOn(api, 'project').mockResolvedValue(detail);
    vi.spyOn(api, 'keys').mockResolvedValue({
      path: '/tmp/keys.env',
      keys: {
        OPENROUTER_API_KEY: { saved: false },
        DEEPGRAM_API_KEY: { saved: false },
        ELEVENLABS_API_KEY: { saved: false }
      },
      ignored_environment: []
    });

    const ctrl = new VoiceController(() => 'proj-dg');
    ctrl.catalog = cat;
    ctrl.detail = detail;
    ctrl.voice.init(cat, 'all', 'deepgram-aura-2');
    ctrl.voice.setFreeFormVoice('deepgram-aura-2', 'aura-2-thalia-en');
    ctrl.voice.style = 'should not be sent';

    // Missing key -> popup, never POSTs
    await ctrl.press();
    expect(ctrl.phase).toBe('popup');
    expect(ctrl.popupMissing).toEqual(['DEEPGRAM_API_KEY']);
    expect(startSpy).not.toHaveBeenCalled();

    // After popup -> confirmation, never POSTs
    await ctrl.afterPopup();
    expect(ctrl.phase).toBe('confirming');
    expect(ctrl.snapshot?.model).toBe('deepgram-aura-2');
    expect(startSpy).not.toHaveBeenCalled();

    const dialogHtml = render(VoiceConfirmDialog, {
      props: {
        open: true,
        snapshot: ctrl.snapshot,
        catalog: cat,
        local: ctrl.local,
        onconfirm: () => undefined,
        ondismiss: () => undefined
      }
    }).body;
    expect(dialogHtml).toContain('Deepgram Aura-2');
    expect(dialogHtml).toContain('This uses your provider quota.');

    // Explicit confirm -> POSTs once with Deepgram model/voice and no instruction
    await ctrl.confirm();
    expect(startSpy).toHaveBeenCalledTimes(1);
    expect(startSpy).toHaveBeenCalledWith('proj-dg', {
      kind: 'synth',
      mode: 'all',
      voice: 'aura-2-thalia-en',
      model: 'deepgram-aura-2',
      confirm: { scenes: 2, characters: 120, model: 'deepgram-aura-2', revision: 'rev-dg-1' }
    });
  });
});
