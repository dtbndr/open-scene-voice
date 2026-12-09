// Local voice providers in the web client (Piper + hf-tts + local fallback). Each row pins a P1 UX rule or the P0 key rule named in its title.
import { describe, expect, it, vi } from 'vitest';
import { api } from '../src/lib/api/client';
import { emptyView } from '../src/lib/jobs/reduce';
import { jobs } from '../src/lib/app.svelte';
import type { Catalog, ProjectDetail } from '../src/lib/api/types';
import { missingKeys } from '../src/lib/keys.svelte';
import { needsOpenRouterKey, updatePlan } from '../src/lib/pack/rules';
import { TOOLS_WORDS } from '../src/lib/tools.svelte';
import { providerName, voiceFailureView } from '../src/lib/voice/failure';
import { VoiceController } from '../src/lib/voice/controller.svelte';
import { MODEL_LABELS, SHORT_LABELS, costLine, defaultVoice, isChecking, localNotReady, localNotReadyText, neededKeys, providerOf, textFields } from '../src/lib/voice/flow';
import { VoiceModel } from '../src/lib/voice/voice.svelte';

const GEMINI_VOICES = ['Kore', 'Leda'];
const PIPER_VOICES = ['en_US-ryan-high', 'en_US-lessac-medium'];
const catalog: Catalog = {
  default_language: 'en-GB',
  providers: {
    vertex: {
      id: 'vertex',
      models: ['gemini-3.8-flash-tts', 'gemini-3.8-flash-lite-tts'],
      env_names: ['GOOGLE_CLOUD_PROJECT', 'VERTEX_AUTHORIZATION_KEY'],
      voices: GEMINI_VOICES,
      accepts_language: true,
      accepts_instruction: true,
      installed: null
    },
    elevenlabs: { id: 'elevenlabs', models: ['eleven_v4'], env_names: ['ELEVENLABS_API_KEY'], voices: null, accepts_language: false, accepts_instruction: false, installed: null },
    piper: { id: 'piper', models: ['piper'], env_names: [], voices: PIPER_VOICES, accepts_language: false, accepts_instruction: false, installed: { piper: false } },
    hf_tts: { id: 'hf_tts', models: ['hf-tts'], env_names: [], voices: ['am_adam', 'af_heart'], accepts_language: false, accepts_instruction: true, installed: { 'hf-tts': false } }
  }
};
const piper = catalog.providers.piper;
const hfTts = catalog.providers.hf_tts;

describe('Local voice Generate', () => {
  it('P1 sends no language or style for Piper or ElevenLabs, and both for Gemini', () => {
    expect(textFields(piper, ' en-GB ', ' calm ')).toEqual({ language: undefined, instruction: undefined });
    expect(textFields(catalog.providers.elevenlabs, 'en-GB', 'calm')).toEqual({ language: undefined, instruction: undefined });
    expect(textFields(catalog.providers.vertex, ' en-GB ', ' calm ')).toEqual({ language: 'en-GB', instruction: 'calm' });
  });

  it('P0 key rule: a keyless local Generate needs no key, so no missing-key popup opens', () => {
    expect(neededKeys(piper)).toEqual([]);
    expect(missingKeys(neededKeys(piper), { keys: {} } as never)).toEqual([]);
  });

  it('P1 a failure names Piper for Piper, Hugging Face TTS for hf_tts, and Local voice for any unknown local spec, never Google Cloud', () => {
    expect(providerName(piper)).toBe('piper');
    expect(providerName(hfTts)).toBe('hf_tts');
    expect(providerName(catalog.providers.vertex)).toBe('google');
    expect(providerName(catalog.providers.elevenlabs)).toBe('elevenlabs');

    const unknownLocal: Catalog['providers'][string] = {
      id: 'future_local',
      models: ['future-local'],
      env_names: [],
      voices: null,
      accepts_language: false,
      accepts_instruction: false,
      installed: { 'future-local': true }
    };
    const fallback = providerName(unknownLocal);
    expect(fallback).toBe('local');
    const view = voiceFailureView({ kind: 'provider_down', status: null, message: '' }, fallback);
    expect(view.text).toContain('Local voice did not answer.');
  });

  it('P1 the not-ready sentence and labels match Piper and omit retired standalone kokoro', () => {
    expect(localNotReadyText('piper')).toBe(
      'Piper is not ready on this computer yet. Open Local tools to see what is missing or set its voices folder.'
    );
    expect(MODEL_LABELS.piper).toBe('Piper (on this computer)');
    expect(SHORT_LABELS.piper).toBe('Piper');
    expect(MODEL_LABELS.kokoro).toBeUndefined();
    expect(SHORT_LABELS.kokoro).toBeUndefined();
    expect(TOOLS_WORDS.labels.kokoro).toBeUndefined();
  });

  it('P1 Voice the rest reads the locked model: an unready locked model is not ready though the chosen radio is ready', () => {
    const ctrl = new VoiceController(() => 'p');
    ctrl.catalog = {
      ...catalog,
      providers: {
        ...catalog.providers,
        hf_tts: { ...hfTts, installed: { 'hf-tts': true } },
        piper: { ...piper, installed: { piper: false } }
      }
    };
    ctrl.detail = { audio: { settings: { model: 'piper' }, scenes: [] } } as never;
    ctrl.voice.mode = 'rest';
    ctrl.voice.modelId = 'hf-tts';
    expect(ctrl.notReady).toBe(true);
  });

  it('P1 an unready local provider needs the not-ready text; checking, ready, and hosted providers do not', () => {
    expect(localNotReady(piper, 'piper')).toBe(true);
    expect(localNotReady({ ...piper, checking: true }, 'piper')).toBe(false);
    expect(isChecking({ ...piper, checking: true })).toBe(true);
    expect(localNotReady({ ...piper, installed: { piper: true } }, 'piper')).toBe(false);
    expect(localNotReady(catalog.providers.vertex, 'gemini-3.8-flash-tts')).toBe(false);
  });

  it('P1 the cost line says free for a local provider and keeps the quota line for hosted ones', () => {
    expect(costLine(2, 30, true)).toContain('Free. Runs on this machine.');
    expect(costLine(2, 30)).toContain('Voicing uses your provider quota.');
  });
});

describe('a lost start answer', () => {
  it.each([
    ['paid', 'gemini-3.8-flash-tts'],
    ['local (another tab may own the adopted run)', 'piper']
  ])('P1 quota: Start again from a local record with a %s pick keeps the paid cancel note', async (_kind, pick) => {
    const live = { state: 'running', job: { kind: 'synth', mode: 'restart', project: 'p', run: 'r1' } } as never;
    const start = vi.spyOn(api, 'startJob').mockRejectedValue(new TypeError('lost'));
    const refresh = vi.spyOn(jobs, 'refresh').mockImplementation(async () => {
      jobs.view = { ...emptyView, current: live };
      return live;
    });
    const ctrl = new VoiceController(() => 'p');
    ctrl.catalog = catalog;
    ctrl.detail = { audio: { settings: { model: 'piper' }, scenes: [] }, script: { scenes: [] } } as never;
    ctrl.voice.mode = 'restart';
    ctrl.voice.modelId = pick;
    ctrl.voice.phase = { phase: 'confirming' };
    ctrl.snapshot = { kind: 'synth', mode: 'restart', model: pick, voice: 'Leda', revision: 'a', scenes: 1, characters: 5 } as never;
    try {
      await ctrl.confirm();
      expect(ctrl.phase).toBe('running');
      expect(ctrl.runLocal).toBe(false);
    } finally {
      start.mockRestore();
      refresh.mockRestore();
      jobs.view = emptyView;
    }
  });
});

describe('the voice follows the provider', () => {
  const model = () => {
    const voice = new VoiceModel();
    voice.init(catalog, 'all', 'gemini-3.8-flash-tts');
    return voice;
  };

  it('P1 Gemini starts on Leda, hf-tts Kokoro voices on af_heart, and back to Gemini restores Leda', () => {
    const voice = model();
    expect(voice.voiceFor(catalog)).toBe('Leda');
    voice.chooseModel(catalog, 'hf-tts');
    expect(voice.voiceFor(catalog)).toBe('af_heart');
    voice.chooseModel(catalog, 'gemini-3.8-flash-tts');
    expect(voice.voiceFor(catalog)).toBe('Leda');
  });

  it('P1 Piper starts on en_US-lessac-medium when present, else falls back to the first listed, and handles empty without crashing', () => {
    expect(defaultVoice(catalog.providers.piper.voices as string[])).toBe('en_US-lessac-medium');
    expect(defaultVoice(['en_GB-cori-high', 'en_US-amy-medium'])).toBe('en_GB-cori-high');
    expect(defaultVoice([])).toBe('');
    expect(defaultVoice(GEMINI_VOICES)).toBe('Leda');
    expect(defaultVoice(['am_adam', 'af_heart'])).toBe('af_heart');

    const emptyPiperCatalog: Catalog = {
      ...catalog,
      providers: {
        ...catalog.providers,
        piper: { ...catalog.providers.piper, voices: [] }
      }
    };
    const voice = new VoiceModel();
    voice.init(emptyPiperCatalog, 'all', 'piper');
    expect(voice.voiceFor(emptyPiperCatalog)).toBe('');
    voice.chooseModel(emptyPiperCatalog, 'gemini-3.8-flash-tts');
    expect(voice.voiceFor(emptyPiperCatalog)).toBe('Leda');
    voice.chooseModel(emptyPiperCatalog, 'piper');
    expect(voice.voiceFor(emptyPiperCatalog)).toBe('');
  });

  it('P1 a model change inside Gemini keeps the voice the user chose', () => {
    const voice = model();
    voice.geminiVoice = 'Kore';
    voice.chooseModel(catalog, 'gemini-3.8-flash-lite-tts');
    expect(voice.voiceFor(catalog)).toBe('Kore');
    expect(providerOf(catalog, voice.modelId)).toBe(catalog.providers.vertex);
  });
});

describe('Local pack', () => {
  it('P0 paid call without confirm: a local pack has listen_scenes 0, so the plan is free and no OpenRouter key is asked for', () => {
    const detail = { can: { align: true }, line_markers: { state: 'none', stale_scenes: [], listen_scenes: 0 } } as unknown as ProjectDetail;
    expect(updatePlan(detail)).toBe('free');
    expect(needsOpenRouterKey(detail)).toBe(false);
  });
});
