// P0/P1 markup warning rules for Web Studio: capability lookup, warning derivation, client audition check,
// and live/frozen pre-confirm warnings on Project Voice and Review redo.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import { startBody, type Snapshot } from '../src/lib/api/confirm';
import type { Catalog, ProjectDetail } from '../src/lib/api/types';
import ReviewConfirmDialog from '../src/lib/components/ReviewConfirmDialog.svelte';
import VoiceChoice from '../src/lib/components/VoiceChoice.svelte';
import VoiceConfirmDialog from '../src/lib/components/VoiceConfirmDialog.svelte';
import { emptyView } from '../src/lib/jobs/reduce';
import { VoiceController } from '../src/lib/voice/controller.svelte';
import { OPENROUTER_CUSTOM_SENTINEL } from '../src/lib/voice/flow';
import {
  deriveMarkupWarnings,
  markupCapabilitiesFor,
  markupWarningLines,
  type MarkupWarnings
} from '../src/lib/voice/markup';
import { ReviewController } from '../src/lib/voice/review.svelte';
import { VoiceModel } from '../src/lib/voice/voice.svelte';

const REVISION = 'a'.repeat(64);

const CATALOG: Catalog = {
  providers: {
    openrouter: {
      id: 'openrouter',
      models: ['google/gemini-3.8-flash-tts', 'fish-audio/s3-pro'],
      env_names: ['OPENROUTER_API_KEY'],
      voices: ['Leda', 'Kore'],
      accepts_instruction: true,
      installed: null,
      accepts_custom_model: true,
      markup_by_model: {
        'google/gemini-3.8-flash-tts': {
          native_pauses: true,
          cues: ['sigh', 'laugh'],
          spans: ['whisper', 'emphasis']
        },
        'fish-audio/s3-pro': {
          native_pauses: true,
          cues: ['sigh'],
          spans: ['whisper']
        }
      }
    },
    elevenlabs: {
      id: 'elevenlabs',
      models: ['eleven_flash_v2_5', 'eleven_v4'],
      env_names: ['ELEVENLABS_API_KEY'],
      voices: null,
      accepts_instruction: false,
      installed: null,
      markup_by_model: {
        eleven_flash_v2_5: { native_pauses: true, cues: [], spans: [] },
        eleven_v4: { native_pauses: true, cues: ['sigh', 'laugh'], spans: ['whisper'] }
      }
    },
    deepgram: {
      id: 'deepgram',
      models: ['deepgram-aura-2'],
      env_names: ['DEEPGRAM_API_KEY'],
      voices: null,
      accepts_instruction: false,
      installed: null,
      markup_by_model: {
        'deepgram-aura-2': { native_pauses: false, cues: [], spans: [] }
      }
    },
    local: {
      id: 'local',
      models: ['local-kokoro'],
      env_names: [],
      voices: ['af_heart'],
      accepts_instruction: false,
      installed: { 'local-kokoro': true },
      markup_by_model: {
        'local-kokoro': { native_pauses: false, cues: [], spans: [] }
      }
    }
  }
};

function makeDetail(
  scenes: ProjectDetail['script']['scenes'],
  overrides: Partial<ProjectDetail> = {}
): ProjectDetail {
  return {
    script: {
      present: true,
      ok: true,
      revision: REVISION,
      problem: null,
      scenes,
      total_characters: scenes.reduce((sum, s) => sum + s.characters, 0)
    },
    audio: {
      scenes: scenes.map((s) => ({
        ordinal: s.ordinal,
        voiced: false,
        recorded: false,
        wav_matches_record: null,
        text_matches: null
      })),
      extra_ordinals: [],
      record: null,
      settings: null
    },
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

describe('markup warning derivation (ui/src/lib/voice/markup.ts)', () => {
  it('P1 deduplicates unsupported tags in first-seen order against model capabilities', () => {
    const scenes = [
      { ordinal: 1, characters: 40, markup: { tags: ['sigh', 'gasp', 'whisper', 'shout'], pause_requests: 1 } },
      { ordinal: 2, characters: 30, markup: { tags: ['shout', 'chuckle', 'gasp'], pause_requests: 1 } }
    ];
    const warnings = deriveMarkupWarnings(scenes, CATALOG, 'google/gemini-3.8-flash-tts');
    expect(warnings.unsupportedTags).toEqual(['gasp', 'shout', 'chuckle']);
    expect(warnings.pauseSplit).toBeNull();
  });

  it('P1 custom/unmapped OpenRouter model falls back to no native pauses, cues, or spans', () => {
    expect(markupCapabilitiesFor(CATALOG, 'openai/gpt-audio-mini')).toEqual({
      native_pauses: false,
      cues: [],
      spans: []
    });
    const scenes = [
      { ordinal: 1, characters: 25, markup: { tags: ['sigh', 'whisper'], pause_requests: 2 } }
    ];
    const warnings = deriveMarkupWarnings(scenes, CATALOG, 'openai/gpt-audio-mini');
    expect(warnings.unsupportedTags).toEqual(['sigh', 'whisper']);
    expect(warnings.pauseSplit).toEqual({ scenes: 1, requests: 2 });
  });

  it('P0 quota: hosted non-native-pause model aggregates split scenes and total requests', () => {
    const scenes = [
      { ordinal: 1, characters: 20, markup: { tags: [], pause_requests: 3 } },
      { ordinal: 2, characters: 15, markup: { tags: [], pause_requests: 1 } },
      { ordinal: 3, characters: 25, markup: { tags: [], pause_requests: 2 } }
    ];
    const warnings = deriveMarkupWarnings(scenes, CATALOG, 'deepgram-aura-2');
    expect(warnings.unsupportedTags).toEqual([]);
    expect(warnings.pauseSplit).toEqual({ scenes: 2, requests: 5 });
    const lines = markupWarningLines(warnings, { modelName: 'Deepgram Aura-2' });
    expect(lines.length).toBe(1);
    expect(lines[0]).toContain('2 scenes');
    expect(lines[0]).toContain('5 hosted requests');
  });

  it('P1 hosted native-pause models return null pauseSplit even when pause_requests > 1', () => {
    const scenes = [
      { ordinal: 1, characters: 20, markup: { tags: [], pause_requests: 4 } }
    ];
    expect(deriveMarkupWarnings(scenes, CATALOG, 'eleven_v4').pauseSplit).toBeNull();
    expect(deriveMarkupWarnings(scenes, CATALOG, 'eleven_flash_v2_5').pauseSplit).toBeNull();
    expect(deriveMarkupWarnings(scenes, CATALOG, 'fish-audio/s3-pro').pauseSplit).toBeNull();
  });

  it('P1 local model never warns about hosted pause splits even with pause_requests > 1', () => {
    const scenes = [
      { ordinal: 1, characters: 20, markup: { tags: ['sigh'], pause_requests: 3 } }
    ];
    const warnings = deriveMarkupWarnings(scenes, CATALOG, 'local-kokoro');
    expect(warnings.unsupportedTags).toEqual(['sigh']);
    expect(warnings.pauseSplit).toBeNull();
  });

  it('P1 plain-text or fully supported scenes produce empty warnings and zero message lines', () => {
    const plainScenes = [
      { ordinal: 1, characters: 20, markup: { tags: [], pause_requests: 1 } },
      { ordinal: 2, characters: 30 }
    ];
    const supportedScenes = [
      { ordinal: 1, characters: 20, markup: { tags: ['sigh', 'whisper'], pause_requests: 2 } }
    ];
    expect(deriveMarkupWarnings(plainScenes, CATALOG, 'deepgram-aura-2')).toEqual({
      unsupportedTags: [],
      pauseSplit: null
    });
    expect(deriveMarkupWarnings(supportedScenes, CATALOG, 'google/gemini-3.8-flash-tts')).toEqual({
      unsupportedTags: [],
      pauseSplit: null
    });
    expect(markupWarningLines({ unsupportedTags: [], pauseSplit: null })).toEqual([]);
  });
});

describe('api.checkAudition client wiring (ui/src/lib/api/client.ts)', () => {
  it('P1 posts { text, model } to POST /api/audition/check and returns the typed answer', async () => {
    const payload = { ok: true as const, unsupported_tags: ['sigh'], pause_requests: 2 };
    const fetchMock = vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(payload), {
        status: 200,
        headers: { 'Content-Type': 'application/json' }
      })
    );
    const result = await api.checkAudition({ text: 'Hello {{sigh}} {{pause:1s}} world.', model: 'deepgram-aura-2' });
    expect(fetchMock).toHaveBeenCalledWith(
      '/api/audition/check',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ text: 'Hello {{sigh}} {{pause:1s}} world.', model: 'deepgram-aura-2' })
      })
    );
    expect(result).toEqual(payload);
  });
});

describe('Project Voice live and frozen markup warnings', () => {
  it('P1 VoiceController scopes live warnings to pending scenes (rest uses unvoiced + locked model; restart uses all + picked model)', () => {
    const ctrl = new VoiceController(() => 'p');
    ctrl.catalog = CATALOG;
    ctrl.detail = makeDetail(
      [
        { ordinal: 1, characters: 20, markup: { tags: ['gasp'], pause_requests: 3 } },
        { ordinal: 2, characters: 25, markup: { tags: ['sigh'], pause_requests: 2 } }
      ],
      {
        audio: {
          scenes: [
            { ordinal: 1, voiced: true, recorded: true, wav_matches_record: true, text_matches: true },
            { ordinal: 2, voiced: false, recorded: false, wav_matches_record: null, text_matches: null }
          ],
          extra_ordinals: [],
          record: {},
          settings: { voice: 'aura-2-thalia-en', model: 'deepgram-aura-2' }
        },
        can: {
          synth: { all: false, rest: true, restart: true },
          synth_scene: true,
          align: false,
          beats: false,
          beats_redo: false,
          pack: false
        }
      }
    );
    // Mode 'rest': only unvoiced scene 2 + locked recorded model (deepgram-aura-2)
    ctrl.voice.mode = 'rest';
    ctrl.voice.modelId = 'google/gemini-3.8-flash-tts';
    expect(ctrl.markupWarnings).toEqual({
      unsupportedTags: ['sigh'],
      pauseSplit: { scenes: 1, requests: 2 }
    });

    // Mode 'restart': all scenes (1 & 2) + picked model (google/gemini-3.8-flash-tts supports sigh and native pauses, not gasp)
    ctrl.voice.mode = 'restart';
    expect(ctrl.markupWarnings).toEqual({
      unsupportedTags: ['gasp'],
      pauseSplit: null
    });

    // Partial custom OpenRouter slug (modelReady === false) suppresses transient fallback warnings.
    ctrl.voice.modelId = OPENROUTER_CUSTOM_SENTINEL;
    ctrl.voice.customOpenRouterModel = 'partial-slug';
    expect(ctrl.modelReady).toBe(false);
    expect(ctrl.markupWarnings).toBeNull();
  });

  it('P1 VoiceChoice renders tonal warning notice when warnings exist and nothing extra when clean', () => {
    const model = new VoiceModel();
    model.init(CATALOG, 'all', 'deepgram-aura-2');
    const warnings: MarkupWarnings = {
      unsupportedTags: ['sigh'],
      pauseSplit: { scenes: 1, requests: 2 }
    };
    const withWarnings = render(VoiceChoice, {
      props: {
        catalog: CATALOG,
        model,
        locked: null,
        modes: ['all'],
        cost: { scenes: 1, characters: 20 },
        canPress: true,
        busy: false,
        unavailable: false,
        markupWarnings: warnings,
        onpress: () => undefined
      }
    }).body;
    expect(withWarnings).toContain('preset-tonal-warning');
    expect(withWarnings).toContain('{{sigh}}');
    expect(withWarnings).toContain('2 hosted requests');

    const clean = render(VoiceChoice, {
      props: {
        catalog: CATALOG,
        model,
        locked: null,
        modes: ['all'],
        cost: { scenes: 1, characters: 20 },
        canPress: true,
        busy: false,
        unavailable: false,
        markupWarnings: { unsupportedTags: [], pauseSplit: null },
        onpress: () => undefined
      }
    }).body;
    expect(clean).not.toContain('preset-tonal-warning');
  });

  it('P0 confirm integrity: VoiceController freezes markup warnings onto snapshot without leaking into startBody, and VoiceConfirmDialog renders them', async () => {
    const freshDetail = makeDetail([
      { ordinal: 1, characters: 20, markup: { tags: ['whisper'], pause_requests: 3 } }
    ]);
    vi.spyOn(api, 'keys').mockResolvedValue({
      path: '/tmp/keys',
      keys: { DEEPGRAM_API_KEY: { saved: true } },
      ignored_environment: []
    });
    vi.spyOn(api, 'project').mockResolvedValue(freshDetail);

    const ctrl = new VoiceController(() => 'p');
    ctrl.catalog = CATALOG;
    ctrl.detail = freshDetail;
    ctrl.voice.init(CATALOG, 'all', 'deepgram-aura-2');
    ctrl.voice.freeFormVoices = { 'deepgram-aura-2': 'aura-2-thalia-en' };

    await ctrl.press();
    expect(ctrl.phase).toBe('confirming');
    expect(ctrl.snapshot?.markupWarnings).toEqual({
      unsupportedTags: ['whisper'],
      pauseSplit: { scenes: 1, requests: 3 }
    });
    expect(Object.isFrozen(ctrl.snapshot)).toBe(true);

    // Mutating detail while confirm dialog is open does not change frozen snapshot warnings.
    ctrl.detail = makeDetail([{ ordinal: 1, characters: 20, markup: { tags: [], pause_requests: 1 } }]);
    expect(ctrl.snapshot?.markupWarnings).toEqual({
      unsupportedTags: ['whisper'],
      pauseSplit: { scenes: 1, requests: 3 }
    });

    // startBody never leaks markupWarnings into the POST /jobs request payload.
    const body = startBody(ctrl.snapshot as Snapshot);
    expect('markupWarnings' in body).toBe(false);

    // VoiceConfirmDialog renders the frozen warning and renders zero warning block when clean.
    const withWarn = render(VoiceConfirmDialog, {
      props: {
        open: true,
        snapshot: ctrl.snapshot,
        catalog: CATALOG,
        local: false,
        onconfirm: () => undefined,
        ondismiss: () => undefined
      }
    }).body;
    expect(withWarn).toContain('preset-tonal-warning');
    expect(withWarn).toContain('{{whisper}}');
    expect(withWarn).toContain('3 hosted requests');

    const cleanShot: Snapshot = {
      ...(ctrl.snapshot as Snapshot),
      markupWarnings: { unsupportedTags: [], pauseSplit: null }
    };
    const cleanHtml = render(VoiceConfirmDialog, {
      props: {
        open: true,
        snapshot: cleanShot,
        catalog: CATALOG,
        local: false,
        onconfirm: () => undefined,
        ondismiss: () => undefined
      }
    }).body;
    expect(cleanHtml).not.toContain('preset-tonal-warning');
  });
});

describe('Review redo frozen single-scene markup warnings', () => {
  it('P0 confirm integrity: ReviewController.askRedo freezes single-scene warnings for target scene + recorded model, and ReviewConfirmDialog renders them', async () => {
    const freshDetail = makeDetail(
      [
        { ordinal: 1, characters: 20, markup: { tags: ['gasp'], pause_requests: 4 } },
        { ordinal: 2, characters: 30, markup: { tags: ['sigh'], pause_requests: 2 } }
      ],
      {
        audio: {
          scenes: [
            { ordinal: 1, voiced: true, recorded: true, wav_matches_record: true, text_matches: true },
            { ordinal: 2, voiced: true, recorded: true, wav_matches_record: true, text_matches: true }
          ],
          extra_ordinals: [],
          record: {},
          settings: { voice: 'aura-2-thalia-en', model: 'deepgram-aura-2' }
        },
        can: {
          synth: { all: false, rest: false, restart: true },
          synth_scene: true,
          align: false,
          beats: false,
          beats_redo: false,
          pack: false
        }
      }
    );

    const fakeApi = {
      project: vi.fn().mockResolvedValue(freshDetail),
      catalog: vi.fn().mockResolvedValue(CATALOG),
      keys: vi.fn(),
      startJob: vi.fn(),
      cancelJob: vi.fn(),
      getJobByRun: vi.fn()
    };
    const fakeJobs = {
      active: false,
      view: emptyView,
      counts: null,
      refresh: vi.fn(),
      listen: vi.fn(() => () => undefined)
    };

    const ctrl = new ReviewController(() => 'p', { api: fakeApi, jobs: fakeJobs });
    ctrl.catalog = CATALOG;
    ctrl.detail = freshDetail;
    ctrl.scene = 2;

    await ctrl.askRedo();
    // Only scene 2's markup is included (not scene 1's 'gasp' or 4 pause requests).
    expect(ctrl.snapshot?.markupWarnings).toEqual({
      unsupportedTags: ['sigh'],
      pauseSplit: { scenes: 1, requests: 2 }
    });
    expect(Object.isFrozen(ctrl.snapshot)).toBe(true);

    // Mutating detail while dialog is open does not mutate frozen snapshot warnings.
    ctrl.detail = makeDetail([{ ordinal: 2, characters: 30, markup: { tags: [], pause_requests: 1 } }]);
    expect(ctrl.snapshot?.markupWarnings).toEqual({
      unsupportedTags: ['sigh'],
      pauseSplit: { scenes: 1, requests: 2 }
    });

    // startBody never leaks markupWarnings.
    const body = startBody(ctrl.snapshot as Snapshot);
    expect('markupWarnings' in body).toBe(false);

    // ReviewConfirmDialog renders the single-scene warning and renders nothing extra when clean.
    const withWarn = render(ReviewConfirmDialog, {
      props: {
        open: true,
        snapshot: ctrl.snapshot,
        settings: freshDetail.audio?.settings,
        catalog: CATALOG,
        onconfirm: () => undefined,
        ondismiss: () => undefined
      }
    }).body;
    expect(withWarn).toContain('preset-tonal-warning');
    expect(withWarn).toContain('{{sigh}}');
    expect(withWarn).toContain('2 hosted requests');

    const cleanShot: Snapshot = {
      ...(ctrl.snapshot as Snapshot),
      markupWarnings: { unsupportedTags: [], pauseSplit: null }
    };
    const cleanHtml = render(ReviewConfirmDialog, {
      props: {
        open: true,
        snapshot: cleanShot,
        settings: freshDetail.audio?.settings,
        catalog: CATALOG,
        onconfirm: () => undefined,
        ondismiss: () => undefined
      }
    }).body;
    expect(cleanHtml).not.toContain('preset-tonal-warning');
  });
});
