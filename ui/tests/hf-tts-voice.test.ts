// Hugging Face TTS (scenevoice-hf-tts) in Local tools, Voice screen, failure views, and catalog-poll sync (WS65 slice D). Each test names its P0/P1 rule.
import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import type { Catalog, ProjectDetail, ToolsView } from '../src/lib/api/types';
import { jobs } from '../src/lib/app.svelte';
import VoiceChoice from '../src/lib/components/VoiceChoice.svelte';
import { TOOLS_WORDS, TOOL_SETTINGS_FOR, ToolsModel, pathLabelFor } from '../src/lib/tools.svelte';
import { VoiceController } from '../src/lib/voice/controller.svelte';
import { providerName, voiceFailureView } from '../src/lib/voice/failure';
import {
  CONFIRM_WORDS,
  MODEL_LABELS,
  SHORT_LABELS,
  VOICE_WORDS,
  confirmNote,
  costLine,
  defaultVoice,
  freeFormVoiceField,
  localNotReadyText
} from '../src/lib/voice/flow';
import { VoiceModel } from '../src/lib/voice/voice.svelte';

function makeCatalog(hfVoices: string[] | null, opts: { hfChecking?: boolean; piperChecking?: boolean } = {}): Catalog {
  return {
    default_language: 'en-GB',
    providers: {
      vertex: {
        id: 'vertex',
        models: ['gemini-3.8-flash-tts'],
        env_names: ['GOOGLE_CLOUD_PROJECT', 'VERTEX_AUTHORIZATION_KEY'],
        voices: ['Kore', 'Leda'],
        accepts_language: true,
        accepts_instruction: true,
        installed: null
      },
      piper: {
        id: 'piper',
        models: ['piper'],
        env_names: [],
        voices: ['en_US-lessac-medium'],
        accepts_language: false,
        accepts_instruction: false,
        installed: { piper: true },
        checking: opts.piperChecking ?? false
      },
      hf_tts: {
        id: 'hf_tts',
        models: ['hf-tts'],
        env_names: [],
        voices: hfVoices,
        accepts_language: false,
        accepts_instruction: true,
        installed: { 'hf-tts': !opts.hfChecking },
        checking: opts.hfChecking ?? false
      }
    }
  };
}

function toolsView(): ToolsView {
  return {
    path: '/tmp/tools.env',
    tools: [
      { name: 'whisper-cli', state: 'ready', available: true, path: '/usr/bin/whisper-cli', message: null },
      { name: 'local-http', state: 'ready', available: true, path: 'http://127.0.0.1:8000', message: null },
      { name: 'scenevoice-hf-tts', state: 'ready', available: true, path: '/usr/local/bin/scenevoice-hf-tts', message: null }
    ],
    settings: [
      { name: 'SCENEVOICE_WHISPER_MODEL', value: '/models/base.bin', source: 'tools file', problem: null },
      { name: 'SCENEVOICE_LOCAL_HTTP_URL', value: 'http://127.0.0.1:8000', source: 'tools file', problem: null },
      { name: 'SCENEVOICE_LOCAL_HTTP_MODEL', value: null, source: null, problem: null },
      { name: 'SCENEVOICE_HF_TTS_MODEL', value: 'Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice', source: 'tools file', problem: null }
    ]
  };
}

describe('Local tools scenevoice-hf-tts card (WS65 slice D)', () => {
  it('P1 scenevoice-hf-tts card exposes SCENEVOICE_HF_TTS_MODEL with Command: path label and approved copy while leaving local-http unchanged', async () => {
    const spy = vi.spyOn(api, 'tools').mockResolvedValue(toolsView());
    try {
      const model = new ToolsModel();
      await model.load();
      expect(TOOL_SETTINGS_FOR['scenevoice-hf-tts']).toEqual(['SCENEVOICE_HF_TTS_MODEL']);
      expect(model.settingsFor('scenevoice-hf-tts').map((s) => s.name)).toEqual(['SCENEVOICE_HF_TTS_MODEL']);
      expect(TOOLS_WORDS.labels['scenevoice-hf-tts']).toBe('Hugging Face TTS (scenevoice-hf-tts)');
      expect(TOOLS_WORDS.settingLabels.SCENEVOICE_HF_TTS_MODEL).toBe('Hugging Face model (SCENEVOICE_HF_TTS_MODEL)');
      expect(pathLabelFor('scenevoice-hf-tts')).toBe('Command:');

      expect(TOOL_SETTINGS_FOR['local-http']).toEqual(['SCENEVOICE_LOCAL_HTTP_URL', 'SCENEVOICE_LOCAL_HTTP_MODEL']);
      expect(TOOLS_WORDS.labels['local-http']).toBe('Local HTTP voices (local-http)');
      expect(pathLabelFor('local-http')).toBe('Server:');
    } finally {
      spy.mockRestore();
    }
  });
});

describe('Voice screen hf-tts flow and wording (WS65 slice D)', () => {
  it('P1 hf-tts radio label, short label, and not-ready text match approved copy', () => {
    expect(MODEL_LABELS['hf-tts']).toBe('Hugging Face TTS (on this computer)');
    expect(SHORT_LABELS['hf-tts']).toBe('Hugging Face TTS');
    expect(localNotReadyText('hf-tts')).toBe(
      'Hugging Face TTS is not ready on this computer yet. Open Local tools to see what is missing or set its model.'
    );
  });

  it('P1 hf_tts fallback voice field uses Voice label and approved hint', () => {
    expect(VOICE_WORDS.hfTtsVoiceHint).toBe('Pre-built voice name for your model (e.g. af_heart, ryan, or default).');
    expect(freeFormVoiceField('hf_tts')).toEqual({
      label: 'Voice',
      hint: 'Pre-built voice name for your model (e.g. af_heart, ryan, or default).'
    });
  });

  it('P1 defaultVoice picks af_heart when Kokoro voices are discovered for hf-tts', () => {
    expect(defaultVoice(['am_adam', 'af_heart', 'bf_emma'])).toBe('af_heart');
    const model = new VoiceModel();
    const readyCatalog = makeCatalog(['am_adam', 'af_heart'], { hfChecking: false });
    model.init(readyCatalog, 'all', 'hf-tts');
    expect(model.voiceFor(readyCatalog)).toBe('af_heart');
  });

  it('P1 VoiceChoice groups hf-tts under On this computer (free), renders fallback voice hint, and uses Free. Runs on this machine.', () => {
    const catalog = makeCatalog(null);
    const model = new VoiceModel();
    model.init(catalog, 'all', 'hf-tts');
    const { body } = render(VoiceChoice, {
      props: {
        catalog,
        model,
        locked: null,
        modes: ['all'],
        cost: { scenes: 2, characters: 120 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined
      }
    });
    expect(body).toContain('On this computer (free)');
    expect(body).toContain('Hugging Face TTS (on this computer)');
    expect(body).toContain('Pre-built voice name for your model (e.g. af_heart, ryan, or default).');
    expect(body).toContain('Free. Runs on this machine.');
    expect(body).not.toContain(CONFIRM_WORDS.localHttp);
  });

  it('P0 paid call without confirm: hf-tts uses CONFIRM_WORDS.free (never CONFIRM_WORDS.localHttp or quota wording)', () => {
    expect(costLine(2, 30, true, 'hf-tts')).toContain(CONFIRM_WORDS.free);
    expect(costLine(2, 30, true, 'hf-tts')).not.toMatch(/quota|configured local server/i);
    expect(confirmNote(true, 'hf-tts')).toBe(CONFIRM_WORDS.free);
    expect(confirmNote(true, 'hf-tts')).not.toBe(CONFIRM_WORDS.localHttp);
  });
});

describe('Voice failure mapping for hf_tts (WS65 slice D)', () => {
  it('P1 failure.ts providerName maps hf_tts to hf_tts, never falling through to local', () => {
    const catalog = makeCatalog(['serena', 'ryan']);
    expect(providerName(catalog.providers.hf_tts)).toBe('hf_tts');
  });

  it('P1 failure.ts voiceFailureView names Hugging Face TTS for hf_tts', () => {
    const catalog = makeCatalog(['serena', 'ryan']);
    const view = voiceFailureView({ kind: 'provider_down', status: 502, message: '' }, providerName(catalog.providers.hf_tts));
    expect(view.text).toContain('Hugging Face TTS did not answer.');
  });
});

describe('VoiceModel.syncCatalog and VoiceController catalog-poll sync (WS65 slice D)', () => {
  it('P1 VoiceModel.syncCatalog syncs geminiVoice to defaultVoice when hf-tts speakers arrive after checking', () => {
    const checkingCatalog = makeCatalog(null, { hfChecking: true });
    const readyCatalog = makeCatalog(['serena', 'ryan'], { hfChecking: false });

    const model = new VoiceModel();
    model.init(checkingCatalog, 'all', 'gemini-3.8-flash-tts');
    expect(model.geminiVoice).toBe('Leda');

    model.chooseModel(checkingCatalog, 'hf-tts');
    expect(model.geminiVoice).toBe('Leda');

    model.syncCatalog(readyCatalog);
    expect(model.geminiVoice).toBe('ryan');
    expect(model.voiceFor(readyCatalog)).toBe('ryan');
  });

  it('P1 VoiceModel.syncCatalog preserves user-selected speaker on subsequent polls and preserves free-form voice when voices is null', () => {
    const checkingCatalog = makeCatalog(null, { hfChecking: true });
    const readyCatalog = makeCatalog(['serena', 'ryan'], { hfChecking: false, piperChecking: true });
    const changedCatalog = makeCatalog(['aiden', 'vivian'], { hfChecking: false });

    const model = new VoiceModel();
    model.init(checkingCatalog, 'all', 'hf-tts');
    model.setFreeFormVoice('hf_tts', 'custom_voice');
    model.syncCatalog(checkingCatalog);
    expect(model.voiceFor(checkingCatalog)).toBe('custom_voice');

    model.syncCatalog(readyCatalog);
    expect(model.geminiVoice).toBe('ryan');

    model.geminiVoice = 'serena';
    model.syncCatalog(readyCatalog);
    expect(model.geminiVoice).toBe('serena');

    // Positive control: if the previously selected voice is no longer in the catalog list, sync updates it.
    model.syncCatalog(changedCatalog);
    expect(model.geminiVoice).toBe('aiden');
  });

  it('P1 VoiceController.#pollCatalog calls syncCatalog on poll without clobbering a subsequent user choice', async () => {
    vi.useFakeTimers();
    const checkingCatalog = makeCatalog(null, { hfChecking: true, piperChecking: true });
    const hfReadyCatalog = makeCatalog(['serena', 'ryan'], { hfChecking: false, piperChecking: true });
    const allReadyCatalog = makeCatalog(['serena', 'ryan'], { hfChecking: false, piperChecking: false });
    const detail = {
      id: 'p1',
      script: { scenes: [{ ordinal: 1, characters: 10 }] },
      audio: null,
      can: { synth: { all: true, rest: false, restart: false } }
    } as unknown as ProjectDetail;

    const projectSpy = vi.spyOn(api, 'project').mockResolvedValue(detail);
    const catalogSpy = vi
      .spyOn(api, 'catalog')
      .mockResolvedValueOnce(checkingCatalog)
      .mockResolvedValueOnce(hfReadyCatalog)
      .mockResolvedValueOnce(allReadyCatalog);
    const refreshSpy = vi.spyOn(jobs, 'refresh').mockResolvedValue({ state: 'idle', job: null });

    const ctrl = new VoiceController(() => 'p1');
    const unmount = ctrl.mount();
    try {
      ctrl.follow('p1');
      await vi.waitFor(() => expect(ctrl.catalog).not.toBeNull());

      ctrl.voice.chooseModel(ctrl.catalog!, 'hf-tts');
      expect(ctrl.voice.geminiVoice).toBe('Leda');

      // First 750ms poll: hf-tts finishes checking with discovered speakers, piper still checking.
      await vi.advanceTimersByTimeAsync(750);
      expect(ctrl.voice.geminiVoice).toBe('ryan');
      expect(ctrl.voice.voiceFor(ctrl.catalog!)).toBe('ryan');

      // User picks another valid speaker while piper is still checking.
      ctrl.voice.geminiVoice = 'serena';

      // Second 750ms poll: piper finishes checking; user's 'serena' choice must be preserved.
      await vi.advanceTimersByTimeAsync(750);
      expect(ctrl.voice.geminiVoice).toBe('serena');
      expect(ctrl.voice.voiceFor(ctrl.catalog!)).toBe('serena');
    } finally {
      unmount();
      projectSpy.mockRestore();
      catalogSpy.mockRestore();
      refreshSpy.mockRestore();
      vi.useRealTimers();
    }
  });
});
