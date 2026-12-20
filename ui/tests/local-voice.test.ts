// Local voice providers in the web client (local-http + generic local fallback). Each row pins a P1 UX rule or the P0 key rule named in its title.
import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import { emptyView } from '../src/lib/jobs/reduce';
import { jobs } from '../src/lib/app.svelte';
import type { Catalog, ProjectDetail } from '../src/lib/api/types';
import ReviewConfirmDialog from '../src/lib/components/ReviewConfirmDialog.svelte';
import VoiceChoice from '../src/lib/components/VoiceChoice.svelte';
import VoicePicker from '../src/lib/components/VoicePicker.svelte';
import { missingKeys } from '../src/lib/keys.svelte';
import { needsOpenRouterKey, updatePlan } from '../src/lib/pack/rules';
import { PACK_WORDS } from '../src/lib/pack/words';
import { TOOL_SETTINGS_FOR, TOOLS_WORDS } from '../src/lib/tools.svelte';
import { providerName, voiceFailureView } from '../src/lib/voice/failure';
import { VoiceController } from '../src/lib/voice/controller.svelte';
import * as flow from '../src/lib/voice/flow';
import { MODEL_LABELS, SHORT_LABELS, costLine, defaultVoice, isChecking, localNotReady, localNotReadyText, neededKeys, providerOf, radioModels, textFields } from '../src/lib/voice/flow';
import { VoiceModel } from '../src/lib/voice/voice.svelte';

const DROPDOWN_VOICES = ['Kore', 'Leda'];
const catalog: Catalog = {
  providers: {
    elevenlabs: { id: 'elevenlabs', models: ['eleven_v4', 'eleven_flash_v2_5'], env_names: ['ELEVENLABS_API_KEY'], voices: null, accepts_instruction: false, installed: null },
    local_http: { id: 'local_http', models: ['local-http'], env_names: [], voices: null, accepts_instruction: true, installed: { 'local-http': false } }
  }
};
const localHttp = catalog.providers.local_http;

describe('Local voice Generate', () => {
  it('P1 sends only accepted text fields per provider (ElevenLabs sends none, local-http sends style)', () => {
    expect(textFields(localHttp, ' calm ')).toEqual({ instruction: 'calm' });
    expect(textFields(catalog.providers.elevenlabs, 'calm')).toEqual({ instruction: undefined });
  });

  it('P0 key rule: a keyless local Generate needs no key, so no missing-key popup opens', () => {
    expect(neededKeys(localHttp)).toEqual([]);
    expect(missingKeys(neededKeys(localHttp), { keys: {} } as never)).toEqual([]);
  });

  it('P1 a failure names Local HTTP server for local_http and Local voice for any unknown local spec', () => {
    expect(providerName(localHttp)).toBe('local_http');
    expect(providerName(catalog.providers.elevenlabs)).toBe('elevenlabs');

    const unknownLocal: Catalog['providers'][string] = {
      id: 'future_local',
      models: ['future-local'],
      env_names: [],
      voices: null,
      accepts_instruction: false,
      installed: { 'future-local': true }
    };
    const fallback = providerName(unknownLocal);
    expect(fallback).toBe('local');
    const view = voiceFailureView({ kind: 'provider_down', status: null, message: '' }, fallback);
    expect(view.text).toContain('Local voice did not answer.');
  });

  it('P1 UI registries expose scenevoice-local, local-http, and local-http-asr and omit retired piper, hf-tts, kokoro, and whisper-cli', () => {
    expect(Object.keys(TOOL_SETTINGS_FOR)).toEqual(['scenevoice-local', 'local-http', 'local-http-asr']);
    expect(Object.keys(TOOLS_WORDS.labels)).toEqual(['scenevoice-local', 'local-http', 'local-http-asr']);
    expect(MODEL_LABELS.piper).toBeUndefined();
    expect(MODEL_LABELS['hf-tts']).toBeUndefined();
    expect(MODEL_LABELS.kokoro).toBeUndefined();
    expect(SHORT_LABELS.piper).toBeUndefined();
    expect(SHORT_LABELS['hf-tts']).toBeUndefined();
    expect(SHORT_LABELS.kokoro).toBeUndefined();
    expect(PACK_WORDS.localNotReady).toBe(
      'Local line timing is not ready. Set up Local starter or configure a Local HTTP server in Local tools, or use OpenRouter.'
    );
    expect(localNotReadyText('local-http')).toBe(
      'Local HTTP server is not ready on this computer yet. Open Local tools to set its URL or check that it is running.'
    );
  });

  it('P1 Voice the rest reads the locked model: an unready locked model is not ready though the chosen radio is ready', () => {
    const ctrl = new VoiceController(() => 'p');
    ctrl.catalog = {
      ...catalog,
      providers: {
        ...catalog.providers,
        local_http: { ...localHttp, installed: { 'local-http': false } }
      }
    };
    ctrl.detail = { audio: { settings: { model: 'local-http' }, scenes: [] } } as never;
    ctrl.voice.mode = 'rest';
    ctrl.voice.modelId = 'eleven_v4';
    expect(ctrl.notReady).toBe(true);
  });

  it('P1 an unready local provider needs the not-ready text; checking, ready, and hosted providers do not', () => {
    expect(localNotReady(localHttp, 'local-http')).toBe(true);
    expect(localNotReady({ ...localHttp, checking: true }, 'local-http')).toBe(false);
    expect(isChecking({ ...localHttp, checking: true })).toBe(true);
    expect(localNotReady({ ...localHttp, installed: { 'local-http': true } }, 'local-http')).toBe(false);
    expect(localNotReady(catalog.providers.elevenlabs, 'eleven_v4')).toBe(false);
  });

  it('P1 the cost line says free for a local provider and keeps the quota line for hosted ones', () => {
    expect(costLine(2, 30, true)).toContain('Free. Runs on this machine.');
    expect(costLine(2, 30)).toContain('Voicing uses your provider quota.');
  });
});

describe('a lost start answer', () => {
  it.each([
    ['paid', 'eleven_v4'],
    ['local (another tab may own the adopted run)', 'local-http']
  ])('P1 quota: Start again from a local record with a %s pick keeps the paid cancel note', async (_kind, pick) => {
    const live = { state: 'running', job: { kind: 'synth', mode: 'restart', project: 'p', run: 'r1' } } as never;
    const start = vi.spyOn(api, 'startJob').mockRejectedValue(new TypeError('lost'));
    const refresh = vi.spyOn(jobs, 'refresh').mockImplementation(async () => {
      jobs.view = { ...emptyView, current: live };
      return live;
    });
    const ctrl = new VoiceController(() => 'p');
    ctrl.catalog = catalog;
    ctrl.detail = { audio: { settings: { model: 'local-http' }, scenes: [] }, script: { scenes: [] } } as never;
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
  it('P1 defaultVoice picks Leda when present, else falls back to the first listed, and handles empty without crashing', () => {
    expect(defaultVoice(DROPDOWN_VOICES)).toBe('Leda');
    expect(defaultVoice(['af_bella', 'af_heart'])).toBe('af_bella');
    expect(defaultVoice([])).toBe('');
  });

  it('P1 a model change inside a provider-wide voice list keeps the voice the user chose', () => {
    const listCatalog: Catalog = {
      providers: {
        hosted_list: {
          id: 'hosted_list',
          models: ['hosted-a', 'hosted-b'],
          env_names: ['OPENROUTER_API_KEY'],
          voices: DROPDOWN_VOICES,
          accepts_instruction: true,
          installed: null
        }
      }
    };
    const voice = new VoiceModel();
    voice.init(listCatalog, 'all', 'hosted-a');
    voice.geminiVoice = 'Kore';
    voice.chooseModel(listCatalog, 'hosted-b');
    expect(voice.voiceFor(listCatalog)).toBe('Kore');
    expect(providerOf(listCatalog, voice.modelId)).toBe(listCatalog.providers.hosted_list);
  });

  it('P1 VoiceModel.syncCatalog adopts discovered local speakers after checking and preserves subsequent user choice', () => {
    const makeLocalCatalog = (voices: string[] | null, checking: boolean): Catalog => ({
      ...catalog,
      providers: {
        ...catalog.providers,
        local_catalog: {
          id: 'local_catalog',
          models: ['local-catalog'],
          env_names: [],
          voices,
          accepts_instruction: false,
          installed: { 'local-catalog': !checking },
          checking
        }
      }
    });
    const checkingCatalog = makeLocalCatalog(null, true);
    const readyCatalog = makeLocalCatalog(['speaker_a', 'speaker_b'], false);
    const changedCatalog = makeLocalCatalog(['speaker_c', 'speaker_d'], false);

    const voice = new VoiceModel();
    voice.init(checkingCatalog, 'all', 'local-catalog');
    voice.setFreeFormVoice('local_catalog', 'custom_voice');
    voice.syncCatalog(checkingCatalog);
    expect(voice.voiceFor(checkingCatalog)).toBe('custom_voice');

    voice.syncCatalog(readyCatalog);
    expect(voice.geminiVoice).toBe('speaker_a');
    expect(voice.voiceFor(readyCatalog)).toBe('speaker_a');

    voice.geminiVoice = 'speaker_b';
    voice.syncCatalog(readyCatalog);
    expect(voice.geminiVoice).toBe('speaker_b');

    // Positive control: if the previously selected voice disappears from the catalog list, sync updates it.
    voice.syncCatalog(changedCatalog);
    expect(voice.geminiVoice).toBe('speaker_c');
  });
});

describe('Local pack', () => {
  it('P0 paid call without confirm: a local pack has listen_scenes 0, so the plan is free and no OpenRouter key is asked for', () => {
    const detail = { can: { align: true }, line_markers: { state: 'none', stale_scenes: [], listen_scenes: 0 } } as unknown as ProjectDetail;
    expect(updatePlan(detail)).toBe('free');
    expect(needsOpenRouterKey(detail)).toBe(false);
  });
});

describe('Local starter packs on Voice screen (WS70 slice D2)', () => {
  function starterCatalog(over: {
    installed?: Record<string, boolean>;
    checking?: boolean;
    voices_by_model?: Record<string, string[]>;
    default_voices_by_model?: Record<string, string>;
    model_labels?: Record<string, string>;
  } = {}): Catalog {
    return {
      providers: {
        local: {
          id: 'local',
          models: ['local-kokoro', 'local-kitten', 'local-piper', 'local-custom'],
          env_names: [],
          voices: [],
          accepts_instruction: false,
          installed: over.installed ?? {
            'local-kokoro': true,
            'local-kitten': true,
            'local-piper': false,
            'local-custom': true
          },
          checking: over.checking ?? false,
          voices_by_model: over.voices_by_model ?? {
            'local-kokoro': ['af_bella', 'af_heart'],
            'local-kitten': ['expr-voice-2-f', 'expr-voice-2-m'],
            'local-custom': ['custom-a', 'custom-b']
          },
          default_voices_by_model: over.default_voices_by_model ?? {
            'local-kokoro': 'af_heart',
            'local-kitten': 'expr-voice-2-m',
            'local-custom': 'custom-b'
          },
          model_labels: over.model_labels ?? {
            'local-kokoro': 'Local — Kokoro',
            'local-kitten': 'Local — Kitten',
            'local-piper': 'Local — Piper',
            'local-custom': 'Local — Custom (my-voice)'
          }
        } as Catalog['providers'][string],
        local_http: catalog.providers.local_http,
        elevenlabs: catalog.providers.elevenlabs
      }
    };
  }

  it('P1 radioModels shows only ready starter packs with dynamic labels, or local-kokoro alone when zero are ready; static starter labels exist', () => {
    const ready = starterCatalog();
    expect(radioModels(ready).filter((r) => r.id.startsWith('local'))).toEqual([
      { id: 'local-kokoro', label: 'Local — Kokoro' },
      { id: 'local-kitten', label: 'Local — Kitten' },
      { id: 'local-custom', label: 'Local — Custom (my-voice)' },
      { id: 'local-http', label: 'Local HTTP server (on this computer)' }
    ]);

    const noneReady = starterCatalog({
      installed: { 'local-kokoro': false, 'local-kitten': false, 'local-piper': false, 'local-custom': false },
      voices_by_model: {},
      default_voices_by_model: {}
    });
    expect(radioModels(noneReady).filter((r) => r.id.startsWith('local'))).toEqual([
      { id: 'local-kokoro', label: 'Local — Kokoro' },
      { id: 'local-http', label: 'Local HTTP server (on this computer)' }
    ]);

    for (const [id, label] of [
      ['local-kokoro', 'Local — Kokoro'],
      ['local-kitten', 'Local — Kitten'],
      ['local-piper', 'Local — Piper'],
      ['local-custom', 'Local — Custom']
    ] as const) {
      expect(MODEL_LABELS[id]).toBe(label);
      expect(SHORT_LABELS[id]).toBe(label);
      expect(localNotReadyText(id)).toContain(label);
    }

    const model = new VoiceModel();
    model.init(ready, 'all', 'local-kokoro');
    const renderedReady = render(VoiceChoice, {
      props: {
        catalog: ready,
        model,
        locked: null,
        modes: ['all'],
        cost: { scenes: 2, characters: 100 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined
      }
    }).body;
    expect(renderedReady).toContain('Local — Custom (my-voice)');
    expect(renderedReady).toContain('af_heart');
    expect(renderedReady).toContain('Free. Runs on this machine.');
    expect(renderedReady).not.toMatch(/quota/i);

    const modelNone = new VoiceModel();
    modelNone.init(noneReady, 'all', 'local-kokoro');
    const renderedNone = render(VoiceChoice, {
      props: {
        catalog: noneReady,
        model: modelNone,
        locked: null,
        modes: ['all'],
        cost: { scenes: 2, characters: 100 },
        canPress: false,
        busy: false,
        unavailable: false,
        onpress: () => undefined
      }
    }).body;
    expect(renderedNone).toContain('Local — Kokoro is not ready on this computer yet.');
    expect(renderedNone).toContain('href="/tools"');
  });

  it('P1 VoiceModel init and intra-provider chooseModel reset starter voice to default_voices_by_model[modelId]', () => {
    const cat = starterCatalog();
    const voice = new VoiceModel();
    voice.init(cat, 'all', 'local-kokoro');
    expect(voice.voiceFor(cat)).toBe('af_heart');

    voice.geminiVoice = 'af_bella';
    voice.chooseModel(cat, 'local-kitten');
    expect(voice.voiceFor(cat)).toBe('expr-voice-2-m');

    voice.chooseModel(cat, 'local-custom');
    expect(voice.voiceFor(cat)).toBe('custom-b');
  });

  it('P1 VoiceModel.syncCatalog reconciles hidden default local-kokoro to first ready starter pack and preserves valid user voice', () => {
    const checkingCat = starterCatalog({
      checking: true,
      installed: { 'local-kokoro': false, 'local-kitten': false, 'local-piper': false, 'local-custom': false },
      voices_by_model: {},
      default_voices_by_model: {}
    });
    const kittenOnlyCat = starterCatalog({
      checking: false,
      installed: { 'local-kokoro': false, 'local-kitten': true, 'local-piper': false, 'local-custom': false },
      voices_by_model: { 'local-kitten': ['expr-voice-2-f', 'expr-voice-2-m'] },
      default_voices_by_model: { 'local-kitten': 'expr-voice-2-m' }
    });

    const voice = new VoiceModel();
    voice.init(checkingCat, 'all', 'local-kokoro');
    expect(voice.modelId).toBe('local-kokoro');

    voice.syncCatalog(kittenOnlyCat);
    expect(voice.modelId).toBe('local-kitten');
    expect(voice.voiceFor(kittenOnlyCat)).toBe('expr-voice-2-m');

    voice.geminiVoice = 'expr-voice-2-f';
    voice.syncCatalog(kittenOnlyCat);
    expect(voice.modelId).toBe('local-kitten');
    expect(voice.voiceFor(kittenOnlyCat)).toBe('expr-voice-2-f');
  });
});

describe('Google Vertex and language retirement contracts (WS71 slice A2)', () => {
  it('P1 retired Gemini Vertex models are omitted from MODEL_LABELS and SHORT_LABELS', () => {
    expect(MODEL_LABELS['gemini-3.8-flash-tts']).toBeUndefined();
    expect(MODEL_LABELS['gemini-3.8-flash-lite-tts']).toBeUndefined();
    expect(SHORT_LABELS['gemini-3.8-flash-tts']).toBeUndefined();
    expect(SHORT_LABELS['gemini-3.8-flash-lite-tts']).toBeUndefined();
    expect(MODEL_LABELS.eleven_v4).toBeDefined();
  });

  it('P1 providerName never returns google', () => {
    const unknownHosted = {
      id: 'hosted',
      models: ['m'],
      env_names: [],
      voices: null,
      accepts_instruction: false,
      installed: null
    };
    expect(providerName(unknownHosted as never)).toBe('elevenlabs');
    expect(providerName(localHttp)).toBe('local_http');
  });

  it('P1 VoiceChoice renders no language input or locked language row while keeping Delivery style', () => {
    const legacyCatalog = {
      providers: {
        local_http: {
          ...localHttp,
          accepts_language: true,
          accepts_instruction: true,
          installed: { 'local-http': true }
        }
      }
    } as unknown as Catalog;
    const model = new VoiceModel();
    model.init(legacyCatalog, 'all', 'local-http');
    const unlocked = render(VoiceChoice, {
      props: {
        catalog: legacyCatalog,
        model,
        locked: null,
        modes: ['all'],
        cost: { scenes: 1, characters: 10 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined
      }
    }).body;
    expect(unlocked).not.toContain('id="voice-language"');
    expect(unlocked).toContain('id="voice-style"');

    const locked = render(VoiceChoice, {
      props: {
        catalog: legacyCatalog,
        model,
        locked: { voice: 'af_sky', model: 'local-http', language: 'en-GB', instruction: 'warm' } as never,
        modes: ['rest'],
        cost: { scenes: 1, characters: 10 },
        canPress: true,
        busy: false,
        unavailable: false,
        onpress: () => undefined
      }
    }).body;
    expect(locked).not.toContain('en-GB');
    expect(locked).toContain('warm');
  });

  it('P1 ReviewConfirmDialog renders no Language line while keeping Delivery style', () => {
    const rendered = render(ReviewConfirmDialog, {
      props: {
        open: true,
        snapshot: { scene: 2, model: 'local-http' } as never,
        settings: { voice: 'af_sky', model: 'local-http', language: 'en-GB', instruction: 'warm' } as never,
        catalog,
        onconfirm: () => undefined,
        ondismiss: () => undefined
      }
    }).body;
    expect(rendered).not.toContain('Language:');
    expect(rendered).toContain('Delivery style: warm');
  });
});

describe('Voice Library & cloning-only models (WS79 slice D)', () => {
  function pocketCatalog(over: {
    installed?: Record<string, boolean>;
    checking?: boolean;
    custom_voices?: Catalog['custom_voices'];
    voices_by_model?: Record<string, string[]>;
    default_voices_by_model?: Record<string, string>;
    cloning_by_model?: Record<string, 'only' | 'both'>;
  } = {}): Catalog {
    return {
      providers: {
        local: {
          id: 'local',
          models: ['local-kokoro', 'local-pocket'],
          env_names: [],
          voices: [],
          accepts_instruction: false,
          installed: over.installed ?? { 'local-kokoro': false, 'local-pocket': true },
          checking: over.checking ?? false,
          voices_by_model: over.voices_by_model ?? { 'local-pocket': ['custom:narrator'] },
          default_voices_by_model: over.default_voices_by_model ?? { 'local-pocket': 'custom:narrator' },
          cloning_by_model: over.cloning_by_model ?? { 'local-pocket': 'only' },
          model_labels: { 'local-kokoro': 'Local — Kokoro', 'local-pocket': 'Local — Pocket (Clone)' }
        },
        local_http: {
          ...catalog.providers.local_http,
          installed: { 'local-http': true },
          cloning_by_model: { 'local-http': 'both' }
        },
        hosted: {
          id: 'hosted',
          models: ['hosted-a'],
          env_names: [],
          voices: ['Leda', 'Kore'],
          accepts_instruction: false,
          installed: null
        }
      },
      custom_voices: over.custom_voices ?? [
        { slug: 'narrator', name: 'Warm Narrator', source: 'upload', duration_s: 6.2 },
        { slug: 'host', name: 'Podcast Host', source: 'design', duration_s: 5.0 }
      ]
    };
  }

  it('P1 local-pocket labels, cloningModeFor, and customVoicesOf expose catalog cloning metadata', () => {
    expect(MODEL_LABELS['local-pocket']).toBe('Local — Pocket (Clone)');
    expect(SHORT_LABELS['local-pocket']).toBe('Local — Pocket (Clone)');

    const cat = pocketCatalog();
    expect(flow.cloningModeFor(cat.providers.local, 'local-pocket')).toBe('only');
    expect(flow.cloningModeFor(cat.providers.local, 'local-kokoro')).toBe('none');
    expect(flow.cloningModeFor(cat.providers.local_http, 'local-http')).toBe('both');
    expect(flow.cloningModeFor(null, 'local-pocket')).toBe('none');

    expect(flow.customVoicesOf(cat)).toEqual(cat.custom_voices);
    expect(flow.customVoicesOf(null)).toEqual([]);
    expect(flow.customVoicesOf({ providers: {} })).toEqual([]);
  });

  it('P1 cloning-only model voiceFor returns custom:<slug> when non-empty and empty string (voiceReady false, never custom:) when 0 custom voices exist', () => {
    const emptyCat = pocketCatalog({ custom_voices: [], voices_by_model: {}, default_voices_by_model: {} });
    const ctrl = new VoiceController(() => 'p');
    ctrl.catalog = emptyCat;
    ctrl.voice.init(emptyCat, 'all', 'local-pocket');
    expect(ctrl.voice.customVoiceSlug).toBe('');
    expect(ctrl.voice.voiceFor(emptyCat)).toBe('');
    expect(ctrl.voiceReady).toBe(false);

    const cat = pocketCatalog();
    ctrl.catalog = cat;
    ctrl.voice.init(cat, 'all', 'local-pocket');
    expect(ctrl.voice.customVoiceSlug).toBe('narrator');
    expect(ctrl.voice.voiceFor(cat)).toBe('custom:narrator');
    expect(ctrl.voiceReady).toBe(true);
  });

  it('P1 VoiceModel.init and chooseModel exclude cloning-only models from geminiVoice so custom:<slug> never pollutes dropdown voice', () => {
    const cat = pocketCatalog();
    const voice = new VoiceModel();
    voice.localHttpMode = 'clone';
    voice.init(cat, 'all', 'local-pocket');
    expect(voice.localHttpMode).toBe('preset');
    expect(voice.customVoiceSlug).toBe('narrator');
    expect(voice.geminiVoice).toBe('Leda');

    // Fallback scan across providers when firstModel has voices=null also skips cloning-only voices_by_model.
    const fallbackOnlyPocket: Catalog = {
      providers: {
        local: {
          id: 'local',
          models: ['local-pocket'],
          env_names: [],
          voices: [],
          accepts_instruction: false,
          installed: { 'local-pocket': true },
          voices_by_model: { 'local-pocket': ['custom:narrator'] },
          default_voices_by_model: { 'local-pocket': 'custom:narrator' },
          cloning_by_model: { 'local-pocket': 'only' }
        },
        elevenlabs: catalog.providers.elevenlabs
      },
      custom_voices: [{ slug: 'narrator', name: 'Warm Narrator', source: 'upload', duration_s: 6.2 }]
    };
    voice.init(fallbackOnlyPocket, 'all', 'eleven_v4');
    expect(voice.geminiVoice).toBe('');

    // chooseModel to cloning-only model preserves geminiVoice rather than overwriting with custom:<slug>.
    voice.init(cat, 'all', 'hosted-a');
    voice.geminiVoice = 'Kore';
    voice.chooseModel(cat, 'local-pocket');
    expect(voice.geminiVoice).toBe('Kore');
    expect(voice.voiceFor(cat)).toBe('custom:narrator');
  });

  it('P1 VoiceModel.syncCatalog always syncs/prunes customVoiceSlug, never pollutes geminiVoice on Pocket-only checking->ready, and preserves user local-http selection', () => {
    const checkingCat = pocketCatalog({
      checking: true,
      installed: { 'local-kokoro': false, 'local-pocket': false },
      voices_by_model: {},
      default_voices_by_model: {},
      custom_voices: [{ slug: 'stale', name: 'Stale', source: 'upload', duration_s: 4.0 }]
    });
    const readyPocketOnly = pocketCatalog({
      checking: false,
      installed: { 'local-kokoro': false, 'local-pocket': true },
      voices_by_model: { 'local-pocket': ['custom:narrator'] },
      default_voices_by_model: { 'local-pocket': 'custom:narrator' },
      custom_voices: [{ slug: 'narrator', name: 'Warm Narrator', source: 'upload', duration_s: 6.2 }]
    });

    // Checking -> Pocket-only ready: switches hidden local-kokoro to local-pocket, prunes stale customVoiceSlug, keeps geminiVoice clean.
    const voice = new VoiceModel();
    voice.init(checkingCat, 'all', 'local-kokoro');
    expect(voice.customVoiceSlug).toBe('stale');
    voice.geminiVoice = 'Kore';
    voice.syncCatalog(readyPocketOnly);
    expect(voice.modelId).toBe('local-pocket');
    expect(voice.customVoiceSlug).toBe('narrator');
    expect(voice.geminiVoice).toBe('Kore');
    expect(voice.voiceFor(readyPocketOnly)).toBe('custom:narrator');

    // Subsequent sync while on local-pocket keeps geminiVoice clean and prunes deleted voice to ''.
    const emptyVoicesCat = pocketCatalog({ custom_voices: [], voices_by_model: { 'local-pocket': ['custom:ghost'] } });
    voice.syncCatalog(emptyVoicesCat);
    expect(voice.customVoiceSlug).toBe('');
    expect(voice.geminiVoice).toBe('Kore');
    expect(voice.voiceFor(emptyVoicesCat)).toBe('');

    // User/handoff local-http + customVoiceSlug is not clobbered when background local checks finish.
    const handoffVoice = new VoiceModel();
    handoffVoice.init(checkingCat, 'all', 'local-kokoro');
    handoffVoice.chooseModel(checkingCat, 'local-http');
    handoffVoice.localHttpMode = 'clone';
    handoffVoice.customVoiceSlug = 'narrator';
    handoffVoice.syncCatalog(readyPocketOnly);
    expect(handoffVoice.modelId).toBe('local-http');
    expect(handoffVoice.localHttpMode).toBe('clone');
    expect(handoffVoice.customVoiceSlug).toBe('narrator');
  });

  it('P1 VoicePicker renders Voice Library select + Manage voices link for cloning-only model, and empty-state /voices link when empty', () => {
    const cat = pocketCatalog();
    const model = new VoiceModel();
    model.init(cat, 'all', 'local-pocket');
    const withVoices = render(VoicePicker, { props: { catalog: cat, model } }).body;
    expect(withVoices).toContain('Warm Narrator (custom:narrator)');
    expect(withVoices).toContain('Podcast Host (custom:host)');
    expect(withVoices).toContain('href="/voices"');
    expect(withVoices).toContain('Manage voices');

    const emptyCat = pocketCatalog({ custom_voices: [], voices_by_model: {}, default_voices_by_model: {} });
    model.init(emptyCat, 'all', 'local-pocket');
    const emptyBody = render(VoicePicker, { props: { catalog: emptyCat, model } }).body;
    expect(emptyBody).toContain('href="/voices"');
    expect(emptyBody).not.toContain('Warm Narrator');
  });
});
