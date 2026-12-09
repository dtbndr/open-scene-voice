// Local HTTP TTS in Local tools and Voice screens (WS63 slice C). Each test names its P0/P1 rule.
import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import type { Catalog, ToolsView } from '../src/lib/api/types';
import VoiceChoice from '../src/lib/components/VoiceChoice.svelte';
import { TOOLS_WORDS, TOOL_SETTINGS_FOR, ToolsModel, pathLabelFor } from '../src/lib/tools.svelte';
import { providerName, voiceFailureView } from '../src/lib/voice/failure';
import {
  CONFIRM_WORDS,
  MODEL_LABELS,
  SHORT_LABELS,
  confirmNote,
  costLine,
  freeFormVoiceField,
  localNotReadyText,
  textFields
} from '../src/lib/voice/flow';
import { VoiceModel } from '../src/lib/voice/voice.svelte';

const catalog: Catalog = {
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
    elevenlabs: {
      id: 'elevenlabs',
      models: ['eleven_flash_v2_5'],
      env_names: ['ELEVENLABS_API_KEY'],
      voices: null,
      accepts_language: false,
      accepts_instruction: false,
      installed: null
    },
    piper: {
      id: 'piper',
      models: ['piper'],
      env_names: [],
      voices: ['en_US-lessac-medium'],
      accepts_language: false,
      accepts_instruction: false,
      installed: { piper: true }
    },
    local_http: {
      id: 'local_http',
      models: ['local-http'],
      env_names: [],
      voices: null,
      accepts_language: false,
      accepts_instruction: true,
      installed: { 'local-http': true }
    }
  }
};

function toolsView(overrides: Partial<Record<string, string | null>> = {}): ToolsView {
  return {
    path: '/tmp/tools.env',
    tools: [
      { name: 'whisper-cli', state: 'ready', available: true, path: '/usr/bin/whisper-cli', message: null },
      { name: 'piper', state: 'not_ready', available: false, path: null, message: 'missing' },
      { name: 'local-http', state: 'ready', available: true, path: 'http://127.0.0.1:8000', message: null }
    ],
    settings: [
      { name: 'SCENEVOICE_WHISPER_MODEL', value: overrides.SCENEVOICE_WHISPER_MODEL ?? '/models/base.bin', source: 'tools file', problem: null },
      { name: 'SCENEVOICE_PIPER_VOICES_DIR', value: overrides.SCENEVOICE_PIPER_VOICES_DIR ?? null, source: null, problem: null },
      { name: 'SCENEVOICE_LOCAL_HTTP_URL', value: overrides.SCENEVOICE_LOCAL_HTTP_URL ?? null, source: null, problem: null },
      { name: 'SCENEVOICE_LOCAL_HTTP_MODEL', value: overrides.SCENEVOICE_LOCAL_HTTP_MODEL ?? null, source: null, problem: null }
    ]
  };
}

describe('Local tools multi-setting cards (WS63 slice C)', () => {
  it('P1 characterization: single-setting CLI tools return their one setting and Command: path label', async () => {
    const spy = vi.spyOn(api, 'tools').mockResolvedValue(toolsView());
    try {
      const model = new ToolsModel();
      await model.load();
      expect(model.settingsFor('whisper-cli').map((s) => s.name)).toEqual(['SCENEVOICE_WHISPER_MODEL']);
      expect(model.settingsFor('piper').map((s) => s.name)).toEqual(['SCENEVOICE_PIPER_VOICES_DIR']);
      expect(model.settingsFor('other-cli')).toEqual([]);
      expect(pathLabelFor('whisper-cli')).toBe('Command:');
      expect(pathLabelFor('piper')).toBe('Command:');
    } finally {
      spy.mockRestore();
    }
  });

  it('P1 local-http card exposes both URL and optional model settings in order with Server: path label and approved copy', async () => {
    const spy = vi.spyOn(api, 'tools').mockResolvedValue(toolsView());
    try {
      const model = new ToolsModel();
      await model.load();
      expect(TOOL_SETTINGS_FOR['local-http']).toEqual(['SCENEVOICE_LOCAL_HTTP_URL', 'SCENEVOICE_LOCAL_HTTP_MODEL']);
      expect(model.settingsFor('local-http').map((s) => s.name)).toEqual([
        'SCENEVOICE_LOCAL_HTTP_URL',
        'SCENEVOICE_LOCAL_HTTP_MODEL'
      ]);
      expect(TOOLS_WORDS.labels['local-http']).toBe('Local HTTP voices (local-http)');
      expect(TOOLS_WORDS.settingLabels.SCENEVOICE_LOCAL_HTTP_URL).toBe('Server URL (SCENEVOICE_LOCAL_HTTP_URL)');
      expect(TOOLS_WORDS.settingLabels.SCENEVOICE_LOCAL_HTTP_MODEL).toBe('Model name, optional (SCENEVOICE_LOCAL_HTTP_MODEL)');
      expect(pathLabelFor('local-http')).toBe('Server:');
    } finally {
      spy.mockRestore();
    }
  });

  it('P1 saving or removing one setting preserves unsaved edits in sibling settings on the same card', async () => {
    const loadSpy = vi.spyOn(api, 'tools').mockResolvedValue(toolsView());
    const saveSpy = vi.spyOn(api, 'saveTool').mockResolvedValue(
      toolsView({ SCENEVOICE_LOCAL_HTTP_URL: 'http://127.0.0.1:8000' })
    );
    const removeSpy = vi.spyOn(api, 'removeTool').mockResolvedValue(
      toolsView({ SCENEVOICE_LOCAL_HTTP_URL: null })
    );
    try {
      const model = new ToolsModel();
      await model.load();
      model.inputs.SCENEVOICE_LOCAL_HTTP_URL = '  http://127.0.0.1:8000  ';
      model.inputs.SCENEVOICE_LOCAL_HTTP_MODEL = 'kokoro-v1';

      await model.save('SCENEVOICE_LOCAL_HTTP_URL');
      expect(model.inputs.SCENEVOICE_LOCAL_HTTP_URL).toBe('http://127.0.0.1:8000');
      expect(model.inputs.SCENEVOICE_LOCAL_HTTP_MODEL).toBe('kokoro-v1');

      await model.remove('SCENEVOICE_LOCAL_HTTP_URL');
      expect(model.inputs.SCENEVOICE_LOCAL_HTTP_URL).toBe('');
      expect(model.inputs.SCENEVOICE_LOCAL_HTTP_MODEL).toBe('kokoro-v1');
    } finally {
      loadSpy.mockRestore();
      saveSpy.mockRestore();
      removeSpy.mockRestore();
    }
  });
});

describe('Voice screen local-http decoupling (WS63 slice C)', () => {
  it('P1 switching between ElevenLabs and Local HTTP preserves each provider free-form voice and init() clears both', () => {
    const model = new VoiceModel();
    model.init(catalog, 'all', 'eleven_flash_v2_5');
    model.setFreeFormVoice('elevenlabs', 'el-voice-123');
    expect(model.voiceFor(catalog)).toBe('el-voice-123');

    model.chooseModel(catalog, 'local-http');
    expect(model.voiceFor(catalog)).toBe('');
    model.setFreeFormVoice('local_http', 'af_sky');
    expect(model.voiceFor(catalog)).toBe('af_sky');

    model.chooseModel(catalog, 'eleven_flash_v2_5');
    expect(model.voiceFor(catalog)).toBe('el-voice-123');

    model.chooseModel(catalog, 'local-http');
    expect(model.voiceFor(catalog)).toBe('af_sky');

    model.init(catalog, 'all', 'local-http');
    expect(model.voiceFor(catalog)).toBe('');
    model.chooseModel(catalog, 'eleven_flash_v2_5');
    expect(model.voiceFor(catalog)).toBe('');
  });

  it('P1 free-form voice label and hint key off spec.id with a neutral fallback', () => {
    expect(freeFormVoiceField('elevenlabs')).toEqual({
      label: 'Voice ID',
      hint: 'Paste the voice ID from your ElevenLabs account.'
    });
    expect(freeFormVoiceField('local_http')).toEqual({
      label: 'Voice',
      hint: 'Pre-built voice name served by your local server.'
    });
    expect(freeFormVoiceField('some_future_provider')).toEqual({
      label: 'Voice',
      hint: ''
    });
  });

  it('P1 VoiceChoice renders Delivery style and local_http label/hint when voices is null and accepts_instruction is true', () => {
    expect(textFields(catalog.providers.local_http, 'en-GB', ' warm, unhurried ')).toEqual({
      language: undefined,
      instruction: 'warm, unhurried'
    });

    const model = new VoiceModel();
    model.init(catalog, 'all', 'local-http');
    model.setFreeFormVoice('local_http', 'af_sky');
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
    expect(body).toContain('id="voice-id"');
    expect(body).toContain('Pre-built voice name served by your local server.');
    expect(body).toContain('id="voice-style"');
    expect(body).toContain('Delivery style');
    expect(body).toContain('Sends text to your configured local server. No API keys are used.');
    expect(body).not.toContain('Paste the voice ID from your ElevenLabs account.');
    expect(body).not.toContain('id="voice-language"');
  });

  it('P0 key leak / paid call without confirm: local-http uses CONFIRM_WORDS.localHttp with zero quota or key wording while other local models keep free and hosted keeps quota', () => {
    const expected = 'Sends text to your configured local server. No API keys are used.';
    expect(CONFIRM_WORDS.localHttp).toBe(expected);

    const localHttpCost = costLine(2, 30, true, 'local-http');
    expect(localHttpCost).toContain(expected);
    expect(localHttpCost).not.toMatch(/quota|SceneVoice key|Free\. Runs on this machine\./i);

    const localHttpConfirm = confirmNote(true, 'local-http');
    expect(localHttpConfirm).toBe(expected);
    expect(localHttpConfirm).not.toMatch(/quota|SceneVoice key|Free\. Runs on this machine\./i);

    for (const model of ['piper', 'hf-tts']) {
      expect(costLine(2, 30, true, model)).toContain('Free. Runs on this machine.');
      expect(confirmNote(true, model)).toBe('Free. Runs on this machine.');
    }

    expect(costLine(2, 30, false, 'gemini-3.8-flash-tts')).toContain('Voicing uses your provider quota.');
    expect(confirmNote(false, 'gemini-3.8-flash-tts')).toBe(CONFIRM_WORDS.quota);
  });

  it('P1 local-http labels and not-ready text match approved copy', () => {
    expect(MODEL_LABELS['local-http']).toBe('Local HTTP server (on this computer)');
    expect(SHORT_LABELS['local-http']).toBe('Local HTTP server');
    expect(localNotReadyText('local-http')).toBe(
      'Local HTTP server is not ready on this computer yet. Open Local tools to set its URL or check that it is running.'
    );
  });

  it('P1 failure.ts names Local HTTP server for local_http, never Local voice or Google Cloud', () => {
    expect(providerName(catalog.providers.local_http)).toBe('local_http');
    const view = voiceFailureView({ kind: 'provider_down', status: 502, message: '' }, 'local_http');
    expect(view.text).toContain('Local HTTP server did not answer.');
  });
});
