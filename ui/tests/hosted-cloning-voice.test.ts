// Hosted voice cloning pickers, ElevenLabs Option 1 UX, and 4-tier /voices -> /try handoff (WS82 slice D).
// Every test names its P0/P1 rule or named security criterion per AGENTS.md.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import type { Catalog, CatalogCustomVoice, KeysView, ProjectDetail } from '../src/lib/api/types';
import { setPendingTryVoice, takePendingTryVoice } from '../src/lib/app.svelte';
import { AuditionController } from '../src/lib/audition/controller.svelte';
import { TryController } from '../src/lib/audition/try.svelte';
import VoicePicker from '../src/lib/components/VoicePicker.svelte';
import { VoiceController } from '../src/lib/voice/controller.svelte';
import {
  MODEL_LABELS,
  OPENROUTER_CUSTOM_SENTINEL,
  SHORT_LABELS,
  cloningModeFor,
  customVoiceOptionLabel,
  isElevenLabsVoiceReady,
  presetTabLabel
} from '../src/lib/voice/flow';
import { VoiceModel } from '../src/lib/voice/voice.svelte';

const GEMINI_VOICES = ['Kore', 'Leda', 'Puck'];

function hostedCatalog(over: {
  custom_voices?: CatalogCustomVoice[];
  pocketReady?: boolean;
  customReady?: boolean;
  customCloning?: boolean;
  httpReady?: boolean;
  includeOpenRouter?: boolean;
  includeElevenLabs?: boolean;
  includeLocalHttp?: boolean;
} = {}): Catalog {
  const providers: Catalog['providers'] = {
    local: {
      id: 'local',
      models: ['local-kokoro', 'local-pocket', 'local-custom'],
      env_names: [],
      voices: [],
      voices_by_model: {
        'local-kokoro': ['af_heart'],
        'local-pocket': ['custom:narrator'],
        'local-custom': over.customCloning ? ['custom:narrator'] : ['speaker_a']
      },
      default_voices_by_model: { 'local-kokoro': 'af_heart' },
      accepts_instruction: false,
      installed: {
        'local-kokoro': true,
        'local-pocket': over.pocketReady ?? false,
        'local-custom': over.customReady ?? false
      },
      checking: false,
      cloning_by_model: {
        'local-pocket': 'only',
        ...(over.customCloning ? { 'local-custom': 'only' as const } : {})
      }
    }
  };
  if (over.includeLocalHttp !== false) {
    providers.local_http = {
      id: 'local_http',
      models: ['local-http'],
      env_names: [],
      voices: null,
      accepts_instruction: true,
      installed: { 'local-http': over.httpReady ?? false },
      checking: false,
      cloning_by_model: { 'local-http': 'both' }
    };
  }
  if (over.includeOpenRouter !== false) {
    providers.openrouter = {
      id: 'openrouter',
      models: ['google/gemini-3.8-flash-tts', 'google/gemini-3.8-flash-lite-tts', 'fish-audio/s3-pro'],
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
      checking: false,
      cloning_by_model: { 'fish-audio/s3-pro': 'only' },
      custom_model_cloning: 'both'
    };
  }
  if (over.includeElevenLabs !== false) {
    providers.elevenlabs = {
      id: 'elevenlabs',
      models: ['eleven_flash_v2_5', 'eleven_v4'],
      env_names: ['ELEVENLABS_API_KEY'],
      voices: null,
      accepts_custom_model: false,
      accepts_instruction: false,
      installed: null,
      checking: false,
      cloning_by_model: { eleven_flash_v2_5: 'both', eleven_v4: 'both' }
    };
  }
  return {
    providers,
    custom_voices: over.custom_voices ?? [
      { slug: 'unlinked', name: 'Unlinked Voice', source: 'upload', duration_s: 5.0, elevenlabs: null },
      {
        slug: 'stale',
        name: 'Stale Voice',
        source: 'upload',
        duration_s: 5.5,
        elevenlabs: { voice_id: 'el_stale', ref_sha256: '0'.repeat(64), stale: true }
      },
      {
        slug: 'ready',
        name: 'Ready Voice',
        source: 'design',
        duration_s: 6.0,
        elevenlabs: { voice_id: 'el_ready', ref_sha256: '1'.repeat(64), stale: false }
      }
    ]
  };
}

function projectDetail(overrides: Partial<ProjectDetail> = {}): ProjectDetail {
  return {
    script: {
      present: true,
      ok: true,
      revision: 'rev-1',
      scenes: [{ ordinal: 1, title: 'Intro', characters: 40 }],
      total_characters: 40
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

function keysView(saved: Record<string, boolean>): KeysView {
  return {
    path: '/tmp/keys.env',
    keys: Object.fromEntries(Object.entries(saved).map(([k, v]) => [k, { saved: v }])),
    ignored_environment: []
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  takePendingTryVoice();
});

describe('Hosted cloning labels and cloningModeFor precedence (WS82 slice D)', () => {
  it('P1 MODEL_LABELS and SHORT_LABELS define Fish Audio S3 Pro display labels', () => {
    expect(MODEL_LABELS['fish-audio/s3-pro']).toBe('Fish Audio S3 Pro — Clone (OpenRouter key)');
    expect(SHORT_LABELS['fish-audio/s3-pro']).toBe('Fish Audio S3 Pro');
  });

  it('P1 cloningModeFor mirrors provider_registry precedence and blocks curated Gemini presets both directly and via custom OpenRouter input', () => {
    const cat = hostedCatalog();
    const or = cat.providers.openrouter;
    const el = cat.providers.elevenlabs;

    expect(cloningModeFor(null, 'fish-audio/s3-pro')).toBe('none');
    expect(cloningModeFor(or, 'fish-audio/s3-pro')).toBe('only');
    expect(cloningModeFor(or, 'google/gemini-3.8-flash-tts')).toBe('none');
    expect(cloningModeFor(or, 'google/gemini-3.8-flash-lite-tts')).toBe('none');
    expect(cloningModeFor(or, OPENROUTER_CUSTOM_SENTINEL)).toBe('both');
    expect(cloningModeFor(or, 'openai/gpt-audio-mini')).toBe('both');
    expect(cloningModeFor(or, 'not-an-openrouter-slug')).toBe('none');
    expect(cloningModeFor(el, 'eleven_flash_v2_5')).toBe('both');
    expect(cloningModeFor(el, 'eleven_v4')).toBe('both');
  });

  it('P1 VoicePicker uses effective model ID for custom OpenRouter so curated Gemini presets hide dual-mode tabs while arbitrary author/slug shows Preset voice | Cloned voice', () => {
    const cat = hostedCatalog();
    const model = new VoiceModel();
    model.init(cat, 'all', OPENROUTER_CUSTOM_SENTINEL);

    // Empty custom input -> sentinel -> 'both' -> renders dual-mode tabs
    const emptyHtml = render(VoicePicker, { props: { catalog: cat, model } }).body;
    expect(emptyHtml).toContain('Preset voice');
    expect(emptyHtml).toContain('Cloned voice');

    // Arbitrary author/slug -> 'both' -> renders dual-mode tabs and allows clone mode
    model.customOpenRouterModel = 'acme/clone-tts';
    model.setModeForProvider('openrouter', 'clone', cat);
    expect(model.voiceFor(cat)).toBe('custom:unlinked');
    const customHtml = render(VoicePicker, { props: { catalog: cat, model } }).body;
    expect(customHtml).toContain('Preset voice');
    expect(customHtml).toContain('Cloned voice');

    // Curated Gemini preset typed into custom OpenRouter input -> effective model ID blocks cloning ('none')
    model.customOpenRouterModel = 'google/gemini-3.8-flash-tts';
    model.setFreeFormVoice('openrouter', 'Leda');
    expect(model.voiceFor(cat)).toBe('Leda');
    const geminiTypedHtml = render(VoicePicker, { props: { catalog: cat, model } }).body;
    expect(geminiTypedHtml).not.toContain('Cloned voice');
  });
});

describe('Per-provider dual-mode state and contextual labels (WS82 slice D)', () => {
  it('P1 providerModes isolates dual-mode state per provider without leaking and localHttpMode delegates to providerModes.local_http', () => {
    const cat = hostedCatalog();
    const model = new VoiceModel();
    model.init(cat, 'all', 'local-http');

    expect(model.modeForProvider('local_http')).toBe('preset');
    expect(model.modeForProvider('elevenlabs')).toBe('preset');
    expect(model.modeForProvider('openrouter')).toBe('preset');

    model.localHttpMode = 'clone';
    expect(model.providerModes.local_http).toBe('clone');
    expect(model.modeForProvider('local_http')).toBe('clone');
    expect(model.modeForProvider('elevenlabs')).toBe('preset');
    expect(model.modeForProvider('openrouter')).toBe('preset');

    model.setModeForProvider('elevenlabs', 'clone', cat);
    expect(model.modeForProvider('elevenlabs')).toBe('clone');
    expect(model.modeForProvider('openrouter')).toBe('preset');
    expect(model.localHttpMode).toBe('clone');
  });

  it('P1 presetTabLabel returns contextual first-tab labels (Server voice, Voice ID, Preset voice) and VoicePicker renders them', () => {
    expect(presetTabLabel('local_http')).toBe('Server voice');
    expect(presetTabLabel('elevenlabs')).toBe('Voice ID');
    expect(presetTabLabel('openrouter')).toBe('Preset voice');

    const cat = hostedCatalog();
    const elModel = new VoiceModel();
    elModel.init(cat, 'all', 'eleven_flash_v2_5');
    const elHtml = render(VoicePicker, { props: { catalog: cat, model: elModel } }).body;
    expect(elHtml).toContain('Voice ID');
    expect(elHtml).toContain('Cloned voice');
  });
});

describe('ElevenLabs Cloned voice Option 1 UX and gating (WS82 slice D)', () => {
  it('P1 isElevenLabsVoiceReady distinguishes fresh linked voices from unlinked and stale voices', () => {
    const voices = hostedCatalog().custom_voices!;
    expect(isElevenLabsVoiceReady(voices[0])).toBe(false); // unlinked
    expect(isElevenLabsVoiceReady(voices[1])).toBe(false); // stale
    expect(isElevenLabsVoiceReady(voices[2])).toBe(true); // fresh linked
  });

  it('P1 ElevenLabs Cloned voice dropdown renders all saved voices with inline not-linked / out-of-sync labels', () => {
    const cat = hostedCatalog();
    const voices = cat.custom_voices!;
    expect(customVoiceOptionLabel(voices[0], 'elevenlabs')).toContain('(not linked to ElevenLabs)');
    expect(customVoiceOptionLabel(voices[1], 'elevenlabs')).toContain('(out of sync with ElevenLabs)');
    expect(customVoiceOptionLabel(voices[2], 'elevenlabs')).not.toContain('not linked');
    expect(customVoiceOptionLabel(voices[2], 'elevenlabs')).not.toContain('out of sync');
    expect(customVoiceOptionLabel(voices[0], 'openrouter')).not.toContain('ElevenLabs');

    const model = new VoiceModel();
    model.init(cat, 'all', 'eleven_flash_v2_5');
    model.setModeForProvider('elevenlabs', 'clone', cat);
    const html = render(VoicePicker, { props: { catalog: cat, model } }).body;
    expect(html).toContain('Unlinked Voice');
    expect(html).toContain('(not linked to ElevenLabs)');
    expect(html).toContain('Stale Voice');
    expect(html).toContain('(out of sync with ElevenLabs)');
    expect(html).toContain('Ready Voice');
  });

  it('P1 ElevenLabs auto-selection triggers (a) chooseModel and (b) setModeForProvider prefer a ready voice without wiping a valid slug when none is ready', () => {
    const cat = hostedCatalog();
    const model = new VoiceModel();
    model.init(cat, 'all', 'eleven_flash_v2_5');
    expect(model.customVoiceSlug).toBe('unlinked');

    // Trigger (b): switching ElevenLabs mode to 'clone' picks ready voice when current is not ready.
    model.setModeForProvider('elevenlabs', 'clone', cat);
    expect(model.customVoiceSlug).toBe('ready');

    // Trigger (a): switching away, picking an unlinked voice, then choosing ElevenLabs (already in clone mode) picks ready voice.
    model.chooseModel(cat, 'fish-audio/s3-pro');
    model.customVoiceSlug = 'unlinked';
    model.chooseModel(cat, 'eleven_v4');
    expect(model.customVoiceSlug).toBe('ready');

    // When NO ready voice exists: preserves valid existing customVoiceSlug (never wipes to '').
    const unreadyCat = hostedCatalog({
      custom_voices: [
        { slug: 'first', name: 'First', source: 'upload', duration_s: 4.0, elevenlabs: null },
        { slug: 'second', name: 'Second', source: 'upload', duration_s: 5.0, elevenlabs: null }
      ]
    });
    const m2 = new VoiceModel();
    m2.init(unreadyCat, 'all', 'eleven_flash_v2_5');
    m2.customVoiceSlug = 'second';
    m2.setModeForProvider('elevenlabs', 'clone', unreadyCat);
    expect(m2.customVoiceSlug).toBe('second');

    // When customVoiceSlug is empty and no ready voice exists -> falls back to customVoices[0].slug.
    m2.customVoiceSlug = '';
    m2.chooseModel(unreadyCat, 'eleven_v4');
    expect(m2.customVoiceSlug).toBe('first');
  });

  it('P1 ElevenLabs syncCatalog (c) fills empty/deleted slug preferring ready voice and never clobbers an explicit user selection on 750ms polls', () => {
    const cat = hostedCatalog();
    const model = new VoiceModel();
    model.init(cat, 'all', 'eleven_flash_v2_5');
    model.setModeForProvider('elevenlabs', 'clone', cat);

    // Explicit user selection of an unlinked voice MUST NOT be clobbered by 750ms syncCatalog poll.
    model.customVoiceSlug = 'unlinked';
    model.syncCatalog(cat);
    expect(model.customVoiceSlug).toBe('unlinked');

    // When slug is empty or deleted, syncCatalog on ElevenLabs clone selects first ready voice.
    model.customVoiceSlug = 'deleted-slug';
    model.syncCatalog(cat);
    expect(model.customVoiceSlug).toBe('ready');
  });

  it('P1 VoiceModel.customVoiceBlockReason and voiceFor gate AuditionController and VoiceController (keeping locked rest unaffected) and render inline warning only when customVoices > 0', () => {
    const cat = hostedCatalog();
    const vCtrl = new VoiceController(() => 'proj-1');
    vCtrl.catalog = cat;
    vCtrl.detail = projectDetail();
    vCtrl.voice.init(cat, 'all', 'eleven_flash_v2_5');
    vCtrl.voice.setModeForProvider('elevenlabs', 'clone', cat);
    const aCtrl = new AuditionController(() => cat, () => vCtrl.voice, { jobsBusy: () => false });

    // Positive control: ready voice -> unblocked.
    expect(vCtrl.voice.customVoiceSlug).toBe('ready');
    expect(vCtrl.voice.customVoiceBlockReason(cat)).toBeNull();
    expect(vCtrl.voice.voiceFor(cat)).toBe('custom:ready');
    expect(vCtrl.voiceReady).toBe(true);
    expect(aCtrl.voiceReady).toBe(true);

    // Unlinked voice -> blocked with 'not_linked' + inline warning + /voices link.
    vCtrl.voice.customVoiceSlug = 'unlinked';
    expect(vCtrl.voice.customVoiceBlockReason(cat)).toBe('not_linked');
    expect(vCtrl.voice.voiceFor(cat)).toBe('');
    expect(vCtrl.voiceReady).toBe(false);
    expect(aCtrl.voiceReady).toBe(false);
    const unlinkedHtml = render(VoicePicker, { props: { catalog: cat, model: vCtrl.voice } }).body;
    expect(unlinkedHtml).toContain('role="alert"');
    expect(unlinkedHtml).toContain('href="/voices"');

    // Stale voice -> blocked with 'out_of_sync' + inline warning.
    vCtrl.voice.customVoiceSlug = 'stale';
    expect(vCtrl.voice.customVoiceBlockReason(cat)).toBe('out_of_sync');
    expect(vCtrl.voice.voiceFor(cat)).toBe('');
    expect(vCtrl.voiceReady).toBe(false);
    expect(aCtrl.voiceReady).toBe(false);

    // Locked 'rest' mode stays unaffected even when picker holds a blocked voice.
    vCtrl.detail = projectDetail({
      audio: {
        scenes: [{ ordinal: 1, voiced: true, recorded: true, wav_matches_record: true, text_matches: true }],
        extra_ordinals: [],
        record: null,
        settings: { model: 'eleven_flash_v2_5', voice: 'custom:ready' }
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
    vCtrl.voice.mode = 'rest';
    expect(vCtrl.voiceReady).toBe(true);

    // 0 saved voices -> blockReason 'missing', VoicePicker shows noCustomVoices without duplicate alert warning.
    const emptyCat = hostedCatalog({ custom_voices: [] });
    const emptyModel = new VoiceModel();
    emptyModel.init(emptyCat, 'all', 'eleven_flash_v2_5');
    emptyModel.setModeForProvider('elevenlabs', 'clone', emptyCat);
    expect(emptyModel.customVoiceBlockReason(emptyCat)).toBe('missing');
    const emptyHtml = render(VoicePicker, { props: { catalog: emptyCat, model: emptyModel } }).body;
    expect(emptyHtml).toContain('No cloned voices saved yet.');
    expect(emptyHtml).not.toContain('role="alert"');
  });
});

describe('Hosted cloning paid-call confirmation and C1 drift refusal (WS82 slice D)', () => {
  it.each([
    ['fish-audio/s3-pro', 'fish-audio/s3-pro', null, 'openrouter', 'OPENROUTER_API_KEY', 'custom:unlinked'],
    ['custom OpenRouter clone', OPENROUTER_CUSTOM_SENTINEL, 'acme/clone-tts', 'openrouter', 'OPENROUTER_API_KEY', 'custom:unlinked'],
    ['ElevenLabs clone', 'eleven_flash_v2_5', null, 'elevenlabs', 'ELEVENLABS_API_KEY', 'custom:ready']
  ])(
    'P0 paid call without confirm: %s gates AuditionController behind confirm dialog and never posts on play()',
    async (_label, modelId, customSlug, providerId, keyName, expectedVoice) => {
      const cat = hostedCatalog();
      const voice = new VoiceModel();
      voice.init(cat, 'all', modelId);
      if (customSlug !== null) voice.customOpenRouterModel = customSlug;
      if (providerId === 'openrouter' && modelId === OPENROUTER_CUSTOM_SENTINEL) {
        voice.setModeForProvider('openrouter', 'clone', cat);
      } else if (providerId === 'elevenlabs') {
        voice.setModeForProvider('elevenlabs', 'clone', cat);
      }
      vi.spyOn(api, 'keys').mockResolvedValue(keysView({ [keyName]: true }));
      vi.spyOn(api, 'checkAudition').mockResolvedValue({ ok: true, unsupported_tags: [], pause_requests: 1 });
      const auditionSpy = vi.spyOn(api, 'audition').mockResolvedValue({
        ok: true,
        id: 'a'.repeat(32),
        audio_url: `/api/audition/${'a'.repeat(32)}.wav`,
        duration_s: 1.2
      });

      const ctl = new AuditionController(() => cat, () => voice, { jobsBusy: () => false });
      ctl.setText('Clone check.');
      await ctl.play();
      expect(ctl.phase).toBe('confirming');
      expect(ctl.confirmSnapshot?.voice).toBe(expectedVoice);
      expect(auditionSpy).not.toHaveBeenCalled();

      // Positive control: confirm() posts once with custom:<slug>.
      await ctl.confirm();
      expect(auditionSpy).toHaveBeenCalledTimes(1);
      expect(auditionSpy.mock.calls[0][0].voice).toBe(expectedVoice);
    }
  );

  it('P1 C1 live ref_sha256 drift refusal surfaces server message cleanly without looping', async () => {
    const cat = hostedCatalog();
    const voice = new VoiceModel();
    voice.init(cat, 'all', 'eleven_flash_v2_5');
    voice.setModeForProvider('elevenlabs', 'clone', cat);
    vi.spyOn(api, 'keys').mockResolvedValue(keysView({ ELEVENLABS_API_KEY: true }));
    vi.spyOn(api, 'checkAudition').mockResolvedValue({ ok: true, unsupported_tags: [], pause_requests: 1 });
    const driftMsg = "Custom voice 'ready' has changed since it was uploaded to ElevenLabs; re-upload in Voices.";
    const auditionSpy = vi.spyOn(api, 'audition').mockResolvedValueOnce({
      ok: false,
      failure: { kind: 'invalid_input', message: driftMsg, status: null }
    });

    const ctl = new AuditionController(() => cat, () => voice, { jobsBusy: () => false });
    await ctl.play();
    await ctl.confirm();
    expect(auditionSpy).toHaveBeenCalledTimes(1);
    expect(ctl.phase).toBe('failed');
    expect(ctl.failureView?.text).toBe(driftMsg);
    expect(ctl.failureView?.buttons).toEqual(['back']);
  });
});

describe('TryController 4-tier /voices -> /try handoff (WS82 slice D)', () => {
  it.each([
    [
      'tier 1: fresh ElevenLabs-linked voice + eleven_flash_v2_5 -> eleven_flash_v2_5 (clone)',
      'ready',
      { pocketReady: true, customReady: true, customCloning: true, httpReady: true },
      'eleven_flash_v2_5',
      'elevenlabs',
      'clone'
    ],
    [
      'tier 2a: unlinked voice + ready local-pocket -> local-pocket',
      'unlinked',
      { pocketReady: true, customReady: true, customCloning: true, httpReady: true },
      'local-pocket',
      'local',
      'preset'
    ],
    [
      'tier 2b: stale ElevenLabs voice + ready cloning local-custom -> local-custom',
      'stale',
      { pocketReady: false, customReady: true, customCloning: true, httpReady: true },
      'local-custom',
      'local',
      'preset'
    ],
    [
      'tier 2c: unlinked voice + ready local-http -> local-http (clone)',
      'unlinked',
      { pocketReady: false, customReady: false, customCloning: false, httpReady: true },
      'local-http',
      'local_http',
      'clone'
    ],
    [
      'tier 3: unlinked voice + no ready local cloning + fish-audio/s3-pro in catalog -> fish-audio/s3-pro',
      'unlinked',
      { pocketReady: false, customReady: false, customCloning: false, httpReady: false },
      'fish-audio/s3-pro',
      'openrouter',
      'preset'
    ],
    [
      'tier 4a: minimal catalog without openrouter falls back to local-http (clone)',
      'unlinked',
      { pocketReady: false, customReady: false, customCloning: false, httpReady: false, includeOpenRouter: false, includeElevenLabs: false },
      'local-http',
      'local_http',
      'clone'
    ],
    [
      'tier 4b: minimal catalog without openrouter or local_http keeps initial model',
      'unlinked',
      { pocketReady: false, customReady: false, customCloning: false, httpReady: false, includeOpenRouter: false, includeElevenLabs: false, includeLocalHttp: false },
      'local-kokoro',
      'local',
      'preset'
    ]
  ])(
    'P1 TryController.load 4-tier handoff (%s)',
    async (_label, slug, catOpts, expectedModel, expectedProvider, expectedMode) => {
      setPendingTryVoice(slug);
      vi.spyOn(api, 'catalog').mockResolvedValueOnce(hostedCatalog(catOpts));
      const ctl = new TryController();
      await ctl.load();

      expect(ctl.voice.modelId).toBe(expectedModel);
      expect(ctl.voice.customVoiceSlug).toBe(slug);
      expect(ctl.voice.modeForProvider(expectedProvider)).toBe(expectedMode);
      expect(takePendingTryVoice()).toBeNull();
    }
  );
});
