// Local HTTP TTS in Local tools and Voice screens (WS63 slice C). Each test names its P0/P1 rule.
import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import type { Catalog, ToolsView } from '../src/lib/api/types';
import VoiceChoice from '../src/lib/components/VoiceChoice.svelte';
import VoicePicker from '../src/lib/components/VoicePicker.svelte';
import { AuditionController } from '../src/lib/audition/controller.svelte';
import { VoiceController } from '../src/lib/voice/controller.svelte';
import { TOOLS_WORDS, TOOL_SETTINGS_FOR, ToolsModel, pathLabelFor } from '../src/lib/tools.svelte';
import { FAILURE_WORDS, providerName, voiceFailureView } from '../src/lib/voice/failure';
import {
  CONFIRM_WORDS,
  MODEL_LABELS,
  SHORT_LABELS,
  VOICE_WORDS,
  confirmNote,
  costLine,
  freeFormVoiceField,
  localNotReadyText,
  textFields
} from '../src/lib/voice/flow';
import { VoiceModel } from '../src/lib/voice/voice.svelte';

const catalog: Catalog = {
  providers: {
    elevenlabs: {
      id: 'elevenlabs',
      models: ['eleven_flash_v2_5'],
      env_names: ['ELEVENLABS_API_KEY'],
      voices: null,
      accepts_instruction: false,
      installed: null
    },
    local_http: {
      id: 'local_http',
      models: ['local-http'],
      env_names: [],
      voices: null,
      accepts_instruction: true,
      installed: { 'local-http': true }
    }
  }
};

function toolsView(overrides: Partial<Record<string, string | null>> = {}): ToolsView {
  return {
    path: '/tmp/tools.env',
    tools: [
      { name: 'local-http', state: 'ready', available: true, path: 'http://127.0.0.1:8000', message: null },
      { name: 'local-http-asr', state: 'ready', available: true, path: 'http://127.0.0.1:8000', message: null }
    ],
    settings: [
      { name: 'SCENEVOICE_LOCAL_HTTP_URL', value: overrides.SCENEVOICE_LOCAL_HTTP_URL ?? null, source: null, problem: null },
      { name: 'SCENEVOICE_LOCAL_HTTP_MODEL', value: overrides.SCENEVOICE_LOCAL_HTTP_MODEL ?? null, source: null, problem: null },
      { name: 'SCENEVOICE_LOCAL_HTTP_DESIGN_URL', value: overrides.SCENEVOICE_LOCAL_HTTP_DESIGN_URL ?? null, source: null, problem: null },
      { name: 'SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL', value: overrides.SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL ?? null, source: null, problem: null },
      { name: 'SCENEVOICE_LOCAL_HTTP_ASR_URL', value: overrides.SCENEVOICE_LOCAL_HTTP_ASR_URL ?? null, source: null, problem: null },
      { name: 'SCENEVOICE_LOCAL_HTTP_ASR_MODEL', value: overrides.SCENEVOICE_LOCAL_HTTP_ASR_MODEL ?? null, source: null, problem: null }
    ]
  };
}

describe('Local tools multi-setting cards (WS63 slice C)', () => {
  it('P1 characterization: unknown CLI tools return no settings and Command: path label', async () => {
    const spy = vi.spyOn(api, 'tools').mockResolvedValue(toolsView());
    try {
      const model = new ToolsModel();
      await model.load();
      expect(model.settingsFor('other-cli')).toEqual([]);
      expect(pathLabelFor('other-cli')).toBe('Command:');
    } finally {
      spy.mockRestore();
    }
  });

  it('P1 local-http card exposes URL, model, and VoiceDesign settings in order with Server: path label and approved copy', async () => {
    const spy = vi.spyOn(api, 'tools').mockResolvedValue(toolsView());
    try {
      const model = new ToolsModel();
      await model.load();
      expect(TOOL_SETTINGS_FOR['local-http']).toEqual([
        'SCENEVOICE_LOCAL_HTTP_URL',
        'SCENEVOICE_LOCAL_HTTP_MODEL',
        'SCENEVOICE_LOCAL_HTTP_DESIGN_URL',
        'SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL'
      ]);
      expect(model.settingsFor('local-http').map((s) => s.name)).toEqual([
        'SCENEVOICE_LOCAL_HTTP_URL',
        'SCENEVOICE_LOCAL_HTTP_MODEL',
        'SCENEVOICE_LOCAL_HTTP_DESIGN_URL',
        'SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL'
      ]);
      expect(TOOLS_WORDS.labels['local-http']).toBe('Local HTTP voices (local-http)');
      expect(TOOLS_WORDS.settingLabels.SCENEVOICE_LOCAL_HTTP_URL).toBe('Server URL (SCENEVOICE_LOCAL_HTTP_URL)');
      expect(TOOLS_WORDS.settingLabels.SCENEVOICE_LOCAL_HTTP_MODEL).toBe('Model name, optional (SCENEVOICE_LOCAL_HTTP_MODEL)');
      expect(TOOLS_WORDS.settingLabels.SCENEVOICE_LOCAL_HTTP_DESIGN_URL).toContain('SCENEVOICE_LOCAL_HTTP_DESIGN_URL');
      expect(TOOLS_WORDS.settingLabels.SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL).toContain('SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL');
      expect(pathLabelFor('local-http')).toBe('Server:');
    } finally {
      spy.mockRestore();
    }
  });

  it('P1 local-http-asr card exposes optional ASR URL and model settings in order with Server: path label and labels', async () => {
    const spy = vi.spyOn(api, 'tools').mockResolvedValue(toolsView());
    try {
      const model = new ToolsModel();
      await model.load();
      expect(TOOL_SETTINGS_FOR['local-http-asr']).toEqual([
        'SCENEVOICE_LOCAL_HTTP_ASR_URL',
        'SCENEVOICE_LOCAL_HTTP_ASR_MODEL'
      ]);
      expect(model.settingsFor('local-http-asr').map((s) => s.name)).toEqual([
        'SCENEVOICE_LOCAL_HTTP_ASR_URL',
        'SCENEVOICE_LOCAL_HTTP_ASR_MODEL'
      ]);
      expect(TOOLS_WORDS.labels['local-http-asr']).toBe('Local HTTP line timing (local-http-asr)');
      expect(TOOLS_WORDS.settingLabels.SCENEVOICE_LOCAL_HTTP_ASR_URL).toContain('SCENEVOICE_LOCAL_HTTP_ASR_URL');
      expect(TOOLS_WORDS.settingLabels.SCENEVOICE_LOCAL_HTTP_ASR_MODEL).toContain('SCENEVOICE_LOCAL_HTTP_ASR_MODEL');
      expect(pathLabelFor('local-http-asr')).toBe('Server:');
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
    expect(textFields(catalog.providers.local_http, ' warm, unhurried ')).toEqual({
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

    expect(costLine(2, 30, true, 'other-local')).toContain('Free. Runs on this machine.');
    expect(confirmNote(true, 'other-local')).toBe('Free. Runs on this machine.');

    expect(costLine(2, 30, false, 'eleven_flash_v2_5')).toContain('Voicing uses your provider quota.');
    expect(confirmNote(false, 'eleven_flash_v2_5')).toBe(CONFIRM_WORDS.quota);
  });

  it('P1 local-http labels and not-ready text match approved copy', () => {
    expect(MODEL_LABELS['local-http']).toBe('Local HTTP server (on this computer)');
    expect(SHORT_LABELS['local-http']).toBe('Local HTTP server');
    expect(localNotReadyText('local-http')).toBe(
      'Local HTTP server is not ready on this computer yet. Open Local tools to set its URL or check that it is running.'
    );
  });

  it('P1 failure.ts names Local HTTP server for local_http, never Local voice', () => {
    expect(providerName(catalog.providers.local_http)).toBe('local_http');
    const view = voiceFailureView({ kind: 'provider_down', status: 502, message: '' }, 'local_http');
    expect(view.text).toContain('Local HTTP server did not answer.');
  });
});

describe('Local HTTP dual-mode Server voice | Cloned voice and reserved custom: prefix (WS79 slice D)', () => {
  function dualCatalog(over: {
    voices?: string[] | null;
    custom_voices?: Catalog['custom_voices'];
  } = {}): Catalog {
    return {
      providers: {
        local_http: {
          id: 'local_http',
          models: ['local-http'],
          env_names: [],
          voices: over.voices === undefined ? null : over.voices,
          accepts_instruction: true,
          installed: { 'local-http': true },
          cloning_by_model: { 'local-http': 'both' }
        }
      },
      custom_voices: over.custom_voices ?? [
        { slug: 'narrator', name: 'Warm Narrator', source: 'upload', duration_s: 6.0 }
      ]
    };
  }

  it('P1 toggling localHttpMode between preset and clone preserves both sides and blocks submission when 0 custom voices exist', () => {
    const cat = dualCatalog();
    const model = new VoiceModel();
    model.init(cat, 'all', 'local-http');
    expect(model.localHttpMode).toBe('preset');
    model.setFreeFormVoice('local_http', 'af_sky');
    expect(model.voiceFor(cat)).toBe('af_sky');

    model.localHttpMode = 'clone';
    expect(model.voiceFor(cat)).toBe('custom:narrator');

    model.localHttpMode = 'preset';
    expect(model.voiceFor(cat)).toBe('af_sky');

    // 0 custom voices -> voiceFor === '' and voiceReady === false in both VoiceController and AuditionController.
    const emptyCat = dualCatalog({ custom_voices: [] });
    const vCtrl = new VoiceController(() => 'p');
    vCtrl.catalog = emptyCat;
    vCtrl.voice.init(emptyCat, 'all', 'local-http');
    vCtrl.voice.localHttpMode = 'clone';
    expect(vCtrl.voice.voiceFor(emptyCat)).toBe('');
    expect(vCtrl.voiceReady).toBe(false);

    const aCtrl = new AuditionController(() => emptyCat, () => vCtrl.voice, { jobsBusy: () => false });
    expect(aCtrl.voiceReady).toBe(false);
  });

  it('P1 reserved custom: prefix in local-http Server voice mode blocks both free-form input and discovered speaker list with inline guidance', () => {
    // 1. Free-form input (voices: null)
    const freeCat = dualCatalog({ voices: null });
    const vCtrl = new VoiceController(() => 'p');
    vCtrl.catalog = freeCat;
    vCtrl.voice.init(freeCat, 'all', 'local-http');
    vCtrl.voice.setFreeFormVoice('local_http', '  custom:narrator  ');
    const aCtrl = new AuditionController(() => freeCat, () => vCtrl.voice, { jobsBusy: () => false });

    const freeErr = vCtrl.voice.presetVoiceError(freeCat);
    expect(freeErr).toBeTruthy();
    expect(vCtrl.voice.voiceFor(freeCat)).toBe('');
    expect(vCtrl.voiceReady).toBe(false);
    expect(aCtrl.voiceReady).toBe(false);

    const freeHtml = render(VoicePicker, { props: { catalog: freeCat, model: vCtrl.voice } }).body;
    expect(freeHtml).toContain(freeErr!);

    // Switching to Cloned voice clears presetVoiceError and allows custom:<slug>.
    vCtrl.voice.localHttpMode = 'clone';
    expect(vCtrl.voice.presetVoiceError(freeCat)).toBeNull();
    expect(vCtrl.voice.voiceFor(freeCat)).toBe('custom:narrator');
    expect(vCtrl.voiceReady).toBe(true);

    // 2. Discovered server speaker list (voices: string[])
    const listCat = dualCatalog({ voices: ['custom:server-clone', 'af_sky'] });
    const listCtrl = new VoiceController(() => 'p');
    listCtrl.catalog = listCat;
    listCtrl.voice.init(listCat, 'all', 'local-http');
    listCtrl.voice.geminiVoice = 'custom:server-clone';
    const listAudition = new AuditionController(() => listCat, () => listCtrl.voice, { jobsBusy: () => false });

    const listErr = listCtrl.voice.presetVoiceError(listCat);
    expect(listErr).toBeTruthy();
    expect(listCtrl.voice.voiceFor(listCat)).toBe('');
    expect(listCtrl.voiceReady).toBe(false);
    expect(listAudition.voiceReady).toBe(false);

    const listHtml = render(VoicePicker, { props: { catalog: listCat, model: listCtrl.voice } }).body;
    expect(listHtml).toContain(listErr!);

    // Positive control: selecting a normal server speaker clears the error.
    listCtrl.voice.geminiVoice = 'af_sky';
    expect(listCtrl.voice.presetVoiceError(listCat)).toBeNull();
    expect(listCtrl.voice.voiceFor(listCat)).toBe('af_sky');
    expect(listCtrl.voiceReady).toBe(true);
  });

  it('P1 VoicePicker renders SegmentedControl (Server voice | Cloned voice) for local-http and switches between server preset and Voice Library', () => {
    const cat = dualCatalog({ voices: null });
    const model = new VoiceModel();
    model.init(cat, 'all', 'local-http');
    const presetBody = render(VoicePicker, { props: { catalog: cat, model } }).body;
    expect(presetBody).toContain('Server voice');
    expect(presetBody).toContain('Cloned voice');
    expect(presetBody).toContain('id="voice-id"');
    expect(presetBody).not.toContain('Warm Narrator (custom:narrator)');
    expect(presetBody).not.toContain(VOICE_WORDS.localHttpCloneStyleHint);

    model.localHttpMode = 'clone';
    const cloneBody = render(VoicePicker, { props: { catalog: cat, model } }).body;
    expect(cloneBody).toContain('Server voice');
    expect(cloneBody).toContain('Cloned voice');
    expect(cloneBody).toContain('Warm Narrator (custom:narrator)');
    expect(cloneBody).toContain('href="/voices"');
    expect(cloneBody).toContain(VOICE_WORDS.localHttpCloneStyleHint);
    expect(VOICE_WORDS.localHttpCloneStyleHint).not.toMatch(/Qwen/i);
  });

  it('P1 audition voiceFailureView surfaces invalid_input reason under sample heading and drops project-scene copy on fallback/provider_down', () => {
    const invalid = voiceFailureView(
      { kind: 'invalid_input', status: 400, message: "HTTP 400: Cloning does not support 'instruct'." },
      'local_http',
      'audition'
    );
    expect(invalid.heading).toBe(FAILURE_WORDS.invalidAuditionHeading);
    expect(invalid.heading).not.toMatch(/script|scenes/i);
    expect(invalid.text).toBe("HTTP 400: Cloning does not support 'instruct'.");

    const localOther = voiceFailureView(
      { kind: 'other', status: 404, message: 'SceneVoice could not finish. Try again.' },
      'local_http',
      'audition'
    );
    expect(localOther.text).toBe(FAILURE_WORDS.auditionLocalHttpGeneric);
    expect(localOther.text).toMatch(/local server logs/i);
    expect(localOther.text).not.toMatch(/scenes/i);

    const down = voiceFailureView({ kind: 'provider_down', status: 503, message: '' }, 'local_http', 'audition');
    expect(down.text).toBe('Local HTTP server did not answer. Try again in a minute.');
    expect(down.text).not.toMatch(/scenes/i);
  });
});
