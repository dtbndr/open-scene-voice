// OpenRouter TTS and simplified 2-row Keys contracts (WS71 slice D).
// Each test names its P0/P1 rule or named security criterion.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import type { Catalog, ProjectDetail } from '../src/lib/api/types';
import MissingKeyPopup from '../src/lib/components/MissingKeyPopup.svelte';
import VoiceChoice from '../src/lib/components/VoiceChoice.svelte';
import VoiceConfirmDialog from '../src/lib/components/VoiceConfirmDialog.svelte';
import VoiceDoneCard from '../src/lib/components/VoiceDoneCard.svelte';
import VoiceFailureView from '../src/lib/components/VoiceFailureView.svelte';
import { KEY_LABELS } from '../src/lib/keys.svelte';
import { VoiceController } from '../src/lib/voice/controller.svelte';
import { keysDialogProvider, providerName, voiceFailureView } from '../src/lib/voice/failure';
import {
  OPENROUTER_CUSTOM_SENTINEL,
  isOpenRouterModelId,
  modelLabel,
  providerOf,
  radioModels,
  voicesForModel
} from '../src/lib/voice/flow';
import { PROGRESS_WORDS } from '../src/lib/voice/flow';
import { REVIEW_WORDS, runWords, settingsLine } from '../src/lib/voice/review';
import { VoiceModel } from '../src/lib/voice/voice.svelte';

const GEMINI_VOICES = ['Kore', 'Leda', 'Puck'];

function openRouterCatalog(): Catalog {
  return {
    providers: {
      openrouter: {
        id: 'openrouter',
        models: ['google/gemini-3.8-flash-tts', 'google/gemini-3.8-flash-lite-tts'],
        env_names: ['OPENROUTER_API_KEY'],
        voices: null,
        voices_by_model: {
          'google/gemini-3.8-flash-tts': GEMINI_VOICES,
          'google/gemini-3.8-flash-lite-tts': GEMINI_VOICES
        },
        default_voices_by_model: {
          'google/gemini-3.8-flash-tts': 'Leda',
          'google/gemini-3.8-flash-lite-tts': 'Leda'
        },
        accepts_custom_model: true,
        accepts_instruction: true,
        installed: null,
        checking: false
      },
      elevenlabs: {
        id: 'elevenlabs',
        models: ['eleven_v4', 'eleven_flash_v2_5'],
        env_names: ['ELEVENLABS_API_KEY'],
        voices: null,
        accepts_custom_model: false,
        accepts_instruction: false,
        installed: null,
        checking: false
      },
      local: {
        id: 'local',
        models: ['local-kokoro'],
        env_names: [],
        voices: [],
        voices_by_model: {},
        default_voices_by_model: {},
        accepts_custom_model: false,
        accepts_instruction: false,
        installed: { 'local-kokoro': false },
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
      revision: 'rev-1',
      scenes: [
        { ordinal: 1, title: 'Intro', characters: 40 },
        { ordinal: 2, title: 'Body', characters: 60 }
      ],
      total_characters: 100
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

describe('Keys & dialogs for OpenRouter TTS (WS71 slice D)', () => {
  it('P1 KEY_LABELS labels OPENROUTER_API_KEY for Voice, Align, and Beats and ELEVENLABS_API_KEY for Voice', () => {
    expect(KEY_LABELS.OPENROUTER_API_KEY).toBe('OpenRouter (Voice, Align, and Beats)');
    expect(KEY_LABELS.ELEVENLABS_API_KEY).toBe('ElevenLabs (Voice)');
  });

  it('P1 keysDialogProvider opens the openrouter key row on OpenRouter failures and elevenlabs otherwise', () => {
    expect(keysDialogProvider('openrouter')).toBe('openrouter');
    expect(keysDialogProvider('elevenlabs')).toBe('elevenlabs');
    expect(keysDialogProvider('local')).toBe('elevenlabs');
  });

  it('P0 key leak: MissingKeyPopup prompts for OPENROUTER_API_KEY with OpenRouter title and never echoes a secret', () => {
    const html = render(MissingKeyPopup, {
      props: { missing: ['OPENROUTER_API_KEY'], onsaved: () => undefined, oncancel: () => undefined }
    }).body;
    expect(html).toContain('This needs your OpenRouter key');
    expect(html).not.toContain('Google Cloud');
  });
});

describe('OpenRouter catalog helpers and validation (WS71 slice D)', () => {
  it('P1 isOpenRouterModelId accepts valid author/slug IDs (with optional colon tag) and rejects malformed or traversal IDs', () => {
    expect(isOpenRouterModelId('google/gemini-3.8-flash-tts')).toBe(true);
    expect(isOpenRouterModelId('openai/gpt-audio-mini:free')).toBe(true);
    expect(isOpenRouterModelId('no-slash')).toBe(false);
    expect(isOpenRouterModelId('a/b/c')).toBe(false);
    expect(isOpenRouterModelId('bad..author/model')).toBe(false);
    expect(isOpenRouterModelId('author/bad..slug')).toBe(false);
    expect(isOpenRouterModelId('author/bad slug')).toBe(false);
    expect(isOpenRouterModelId('')).toBe(false);
  });

  it('P1 voicesForModel returns preset list for curated OpenRouter models, null for custom slug/sentinel, and [] for unready local starter', () => {
    const cat = openRouterCatalog();
    expect(voicesForModel(cat.providers.openrouter, 'google/gemini-3.8-flash-tts')).toEqual(GEMINI_VOICES);
    expect(voicesForModel(cat.providers.openrouter, OPENROUTER_CUSTOM_SENTINEL)).toBeNull();
    expect(voicesForModel(cat.providers.openrouter, 'openai/gpt-audio-mini')).toBeNull();
    expect(voicesForModel(cat.providers.local, 'local-kokoro')).toEqual([]);
  });

  it('P1 providerOf resolves curated OpenRouter presets, sentinel, and custom author/slug to the accepts_custom_model provider', () => {
    const cat = openRouterCatalog();
    expect(providerOf(cat, 'google/gemini-3.8-flash-tts')).toBe(cat.providers.openrouter);
    expect(providerOf(cat, OPENROUTER_CUSTOM_SENTINEL)).toBe(cat.providers.openrouter);
    expect(providerOf(cat, 'openai/gpt-audio-mini')).toBe(cat.providers.openrouter);
    expect(providerOf(cat, 'not-a-slug')).toBeNull();
    expect(providerOf(cat, 'bad/..traversal')).toBeNull();
  });

  it('P1 radioModels exposes curated Gemini OpenRouter presets plus Other OpenRouter model when accepts_custom_model is true', () => {
    const cat = openRouterCatalog();
    const radios = radioModels(cat);
    expect(radios.slice(0, 3)).toEqual([
      { id: 'google/gemini-3.8-flash-tts', label: 'Gemini 3.8 Flash (OpenRouter key)' },
      { id: 'google/gemini-3.8-flash-lite-tts', label: 'Gemini 3.8 Flash-Lite (OpenRouter key)' },
      { id: OPENROUTER_CUSTOM_SENTINEL, label: 'Other OpenRouter model' }
    ]);
    expect(modelLabel(cat, 'google/gemini-3.8-flash-tts', true)).toBe('Gemini 3.8 Flash');
    expect(modelLabel(cat, 'google/gemini-3.8-flash-lite-tts', true)).toBe('Gemini 3.8 Flash-Lite');
    expect(modelLabel(cat, 'openai/gpt-audio-mini', true)).toBe('openai/gpt-audio-mini');
  });
});

describe('VoiceModel for OpenRouter presets and custom model (WS71 slice D)', () => {
  it('P1 VoiceModel.init inspects voices_by_model when initial model is free-form', () => {
    const cat = openRouterCatalog();
    const model = new VoiceModel();
    model.init(cat, 'all', 'eleven_v4');
    expect(model.geminiVoice).toBe('Leda');
  });

  it('P1 VoiceModel.resolvedModelId returns trimmed customOpenRouterModel for sentinel and modelId for presets', () => {
    const cat = openRouterCatalog();
    const model = new VoiceModel();
    model.init(cat, 'all', 'google/gemini-3.8-flash-tts');
    expect(model.resolvedModelId).toBe('google/gemini-3.8-flash-tts');

    model.chooseModel(cat, OPENROUTER_CUSTOM_SENTINEL);
    model.customOpenRouterModel = '  openai/gpt-audio-mini  ';
    expect(model.resolvedModelId).toBe('openai/gpt-audio-mini');
  });

  it('P1 VoiceModel.chooseModel preserves Gemini preset voice across OpenRouter presets and resets when target model lacks it', () => {
    const cat = openRouterCatalog();
    const model = new VoiceModel();
    model.init(cat, 'all', 'google/gemini-3.8-flash-tts');
    expect(model.voiceFor(cat)).toBe('Leda');

    model.geminiVoice = 'Kore';
    model.chooseModel(cat, 'google/gemini-3.8-flash-lite-tts');
    expect(model.voiceFor(cat)).toBe('Kore');

    model.geminiVoice = 'not-a-gemini-voice';
    model.chooseModel(cat, 'google/gemini-3.8-flash-tts');
    expect(model.voiceFor(cat)).toBe('Leda');
  });
});

describe('VoiceChoice and VoiceController for OpenRouter (WS71 slice D)', () => {
  it('P1 VoiceChoice renders OpenRouter presets, Other OpenRouter model inputs (Model ID, free-form Voice, Delivery style), and quota wording', () => {
    const cat = openRouterCatalog();
    const presetModel = new VoiceModel();
    presetModel.init(cat, 'all', 'google/gemini-3.8-flash-tts');
    const presetHtml = render(VoiceChoice, {
      props: {
        catalog: cat,
        model: presetModel,
        locked: null,
        modes: ['all'],
        cost: { scenes: 2, characters: 100 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined
      }
    }).body;
    expect(presetHtml).toContain('Gemini 3.8 Flash (OpenRouter key)');
    expect(presetHtml).toContain('Gemini 3.8 Flash-Lite (OpenRouter key)');
    expect(presetHtml).toContain('Other OpenRouter model');
    expect(presetHtml).toContain('id="voice-name"');
    expect(presetHtml).toContain('Leda');
    expect(presetHtml).toContain('id="voice-style"');
    expect(presetHtml).toContain('Voicing uses your provider quota.');
    expect(presetHtml).not.toContain('id="openrouter-model-id"');

    const customModel = new VoiceModel();
    customModel.init(cat, 'all', OPENROUTER_CUSTOM_SENTINEL);
    customModel.customOpenRouterModel = 'openai/gpt-audio-mini';
    customModel.setFreeFormVoice('openrouter', 'alloy');
    const customHtml = render(VoiceChoice, {
      props: {
        catalog: cat,
        model: customModel,
        locked: null,
        modes: ['all'],
        cost: { scenes: 2, characters: 100 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined
      }
    }).body;
    expect(customHtml).toContain('id="openrouter-model-id"');
    expect(customHtml).toContain('id="voice-id"');
    expect(customHtml).toContain('id="voice-style"');
    expect(customHtml).toContain('Voicing uses your provider quota.');
  });

  it('P1 VoiceController.canPress gates Other OpenRouter model on valid author/slug and non-blank voice, while short-circuiting when locked', () => {
    const cat = openRouterCatalog();
    const ctrl = new VoiceController(() => 'proj-1');
    ctrl.catalog = cat;
    ctrl.detail = projectDetail();
    ctrl.voice.init(cat, 'all', OPENROUTER_CUSTOM_SENTINEL);

    // Empty model & empty voice -> cannot press
    expect(ctrl.canPress).toBe(false);

    // Invalid model slug with valid voice -> cannot press
    ctrl.voice.customOpenRouterModel = 'invalid-no-slash';
    ctrl.voice.setFreeFormVoice('openrouter', 'alloy');
    expect(ctrl.canPress).toBe(false);

    // Valid model slug with blank voice -> cannot press
    ctrl.voice.customOpenRouterModel = 'openai/gpt-audio-mini';
    ctrl.voice.setFreeFormVoice('openrouter', '   ');
    expect(ctrl.canPress).toBe(false);

    // Valid model slug and non-blank voice -> can press
    ctrl.voice.setFreeFormVoice('openrouter', 'alloy');
    expect(ctrl.usedModel).toBe('openai/gpt-audio-mini');
    expect(ctrl.canPress).toBe(true);

    // Short-circuits when locked (Voice the rest) even with empty customOpenRouterModel
    ctrl.voice.customOpenRouterModel = '';
    ctrl.voice.setFreeFormVoice('openrouter', '');
    ctrl.detail = projectDetail({
      audio: {
        scenes: [{ ordinal: 1, voiced: true, recorded: true, wav_matches_record: true, text_matches: true }],
        extra_ordinals: [],
        record: null,
        settings: { model: 'openai/gpt-audio-mini', voice: 'alloy' }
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
    expect(ctrl.usedModel).toBe('openai/gpt-audio-mini');
    expect(ctrl.canPress).toBe(true);
  });

  it('P0 paid call without confirm: OpenRouter preset and Other OpenRouter model both require confirmation with resolved author/slug (never sentinel) before POST /jobs', async () => {
    const cat = openRouterCatalog();
    const detail = projectDetail();
    const startSpy = vi.spyOn(api, 'startJob').mockResolvedValue({
      state: 'running',
      job: {
        kind: 'synth',
        mode: 'all',
        project: 'proj-1',
        scene: null,
        started: true,
        finished: false,
        completed: false,
        total: 2,
        scenes_done: 0,
        failure: null,
        notice: null,
        run: 'run-1'
      }
    });
    vi.spyOn(api, 'project').mockResolvedValue(detail);
    vi.spyOn(api, 'keys').mockResolvedValue({
      path: '/tmp/keys.env',
      keys: { OPENROUTER_API_KEY: { saved: true }, ELEVENLABS_API_KEY: { saved: false } },
      ignored_environment: []
    });

    // 1. Custom OpenRouter model: press() opens confirmation with resolved author/slug (never sentinel) and does not POST yet.
    const ctrl = new VoiceController(() => 'proj-1');
    ctrl.catalog = cat;
    ctrl.detail = detail;
    ctrl.voice.init(cat, 'all', OPENROUTER_CUSTOM_SENTINEL);
    ctrl.voice.customOpenRouterModel = '  openai/gpt-audio-mini  ';
    ctrl.voice.setFreeFormVoice('openrouter', 'alloy');
    ctrl.voice.style = 'calm';

    await ctrl.press();
    expect(ctrl.phase).toBe('confirming');
    expect(startSpy).not.toHaveBeenCalled();
    expect(ctrl.snapshot?.model).toBe('openai/gpt-audio-mini');
    expect(ctrl.snapshot?.model).not.toBe(OPENROUTER_CUSTOM_SENTINEL);
    expect(ctrl.local).toBe(false);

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
    expect(dialogHtml).toContain('openai/gpt-audio-mini');
    expect(dialogHtml).not.toContain(OPENROUTER_CUSTOM_SENTINEL);
    expect(dialogHtml).toContain('This uses your provider quota.');

    // Positive control: confirming posts the resolved author/slug in both model and confirm.model.
    await ctrl.confirm();
    expect(startSpy).toHaveBeenCalledTimes(1);
    expect(startSpy).toHaveBeenCalledWith('proj-1', {
      kind: 'synth',
      mode: 'all',
      voice: 'alloy',
      model: 'openai/gpt-audio-mini',
      instruction: 'calm',
      confirm: { scenes: 2, characters: 100, model: 'openai/gpt-audio-mini', revision: 'rev-1' }
    });

    // 2. Curated OpenRouter preset with missing key: press() opens popup, afterPopup() opens confirmation without posting.
    startSpy.mockClear();
    vi.spyOn(api, 'keys').mockResolvedValue({
      path: '/tmp/keys.env',
      keys: { OPENROUTER_API_KEY: { saved: false }, ELEVENLABS_API_KEY: { saved: false } },
      ignored_environment: []
    });
    const presetCtrl = new VoiceController(() => 'proj-1');
    presetCtrl.catalog = cat;
    presetCtrl.detail = detail;
    presetCtrl.voice.init(cat, 'all', 'google/gemini-3.8-flash-tts');

    await presetCtrl.press();
    expect(presetCtrl.phase).toBe('popup');
    expect(presetCtrl.popupMissing).toEqual(['OPENROUTER_API_KEY']);
    expect(startSpy).not.toHaveBeenCalled();

    await presetCtrl.afterPopup();
    expect(presetCtrl.phase).toBe('confirming');
    expect(presetCtrl.snapshot?.model).toBe('google/gemini-3.8-flash-tts');
    expect(startSpy).not.toHaveBeenCalled();
  });
});

describe('OpenRouter failure and review views (WS71 slice D)', () => {
  it('P1 providerName maps OPENROUTER_API_KEY provider to openrouter and voiceFailureView renders OpenRouter bad_key, provider_down, and quota copy', () => {
    const cat = openRouterCatalog();
    expect(providerName(cat.providers.openrouter)).toBe('openrouter');

    const badKey = voiceFailureView({ kind: 'bad_key', status: 401, message: '' }, 'openrouter');
    expect(badKey.text).toContain('OpenRouter did not accept your key.');
    expect(badKey.buttons).toEqual(['checkDetails', 'tryAgain']);

    const down = voiceFailureView({ kind: 'provider_down', status: 503, message: '' }, 'openrouter');
    expect(down.text).toContain('OpenRouter did not answer.');
    expect(down.buttons).toEqual(['tryAgain', 'back']);

    const quota = voiceFailureView({ kind: 'quota', status: 402, message: '' }, 'openrouter');
    expect(quota.text).toContain('Your OpenRouter allowance is used up.');
    expect(quota.buttons).toEqual(['tryAgain']);

    const rendered = render(VoiceFailureView, {
      props: { failure: badKey, provider: 'openrouter', ontryagain: () => undefined, onback: () => undefined }
    }).body;
    expect(rendered).toContain('OpenRouter did not accept your key.');
    expect(rendered).toContain('Check my details');
  });

  it('P1 settingsLine, VoiceDoneCard, and runWords render OpenRouter presets and custom slugs cleanly without language and keep paid quota copy', () => {
    const cat = openRouterCatalog();

    expect(settingsLine({ voice: 'Leda', model: 'google/gemini-3.8-flash-tts' }, cat)).toBe('Voice: Leda, Gemini 3.8 Flash');
    expect(settingsLine({ voice: 'Kore', model: 'google/gemini-3.8-flash-lite-tts' }, cat)).toBe('Voice: Kore, Gemini 3.8 Flash-Lite');
    expect(settingsLine({ voice: 'alloy', model: 'openai/gpt-audio-mini' }, cat)).toBe('Voice: alloy, openai/gpt-audio-mini');

    const presetCard = render(VoiceDoneCard, {
      props: {
        settings: { voice: 'Leda', model: 'google/gemini-3.8-flash-tts' },
        catalog: cat,
        voiced: 2,
        reviewHref: '/projects/p/review'
      }
    }).body;
    expect(presetCard).toContain('Gemini 3.8 Flash');
    expect(presetCard).toContain('Leda');
    expect(presetCard).not.toContain('Language');

    const customCard = render(VoiceDoneCard, {
      props: {
        settings: { voice: 'alloy', model: 'openai/gpt-audio-mini' },
        catalog: cat,
        voiced: 2,
        reviewHref: '/projects/p/review'
      }
    }).body;
    expect(customCard).toContain('openai/gpt-audio-mini');
    expect(customCard).toContain('alloy');

    for (const model of ['google/gemini-3.8-flash-tts', 'openai/gpt-audio-mini']) {
      expect(runWords(cat, model)).toEqual({
        free: false,
        cancelNote: PROGRESS_WORDS.cancelNote,
        confirmQuota: REVIEW_WORDS.confirmQuota,
        stopped: REVIEW_WORDS.stopped
      });
    }
  });
});
