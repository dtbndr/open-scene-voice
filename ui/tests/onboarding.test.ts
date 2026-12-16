// Onboarding rules (WS74 Slice A): P1 setup-card/CTA visibility, SSR single-primary invariant, and paid-call security.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import type { KeysView, StarterModel, ToolEntry, ToolsView } from '../src/lib/api/types';
import KeysPanel from '../src/lib/components/KeysPanel.svelte';
import VoiceSetupCard from '../src/lib/components/VoiceSetupCard.svelte';
import { KeysModel } from '../src/lib/keys.svelte';
import {
  STARTER_PACKS,
  localVoiceStatus,
  saveKeyWithCallback,
  showContinueToProjects,
  showVoiceSetupCard
} from '../src/lib/onboarding';

function makeKeys(savedNames: readonly string[] = []): KeysView {
  const saved = new Set(savedNames);
  return {
    path: '/scratch/keys.env',
    keys: {
      ELEVENLABS_API_KEY: { saved: saved.has('ELEVENLABS_API_KEY') },
      OPENROUTER_API_KEY: { saved: saved.has('OPENROUTER_API_KEY') },
      DEEPGRAM_API_KEY: { saved: saved.has('DEEPGRAM_API_KEY') }
    },
    ignored_environment: []
  };
}

function makeTool(overrides: Partial<ToolEntry> & { name: string }): ToolEntry {
  return {
    state: 'not_ready',
    available: false,
    path: null,
    message: null,
    ...overrides
  };
}

function makeTools(tools: ToolEntry[]): ToolsView {
  return {
    path: '/scratch/tools.env',
    tools,
    settings: []
  };
}

function makeModel(overrides: Partial<StarterModel> = {}): StarterModel {
  return {
    id: 'kokoro-en-v0_19',
    pack: 'kokoro',
    model_type: 'kokoro',
    speakers: ['af_heart'],
    default_speaker: 'af_heart',
    ...overrides
  };
}

function countMatches(html: string, needle: string): number {
  return html.split(needle).length - 1;
}

function makeLoadedKeysModel(savedNames: readonly string[] = []): KeysModel {
  const model = new KeysModel();
  model.loaded = true;
  for (const name of savedNames) {
    if (name in model.fields) {
      model.fields[name as keyof typeof model.fields].saved = true;
    }
  }
  return model;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('P1 showVoiceSetupCard & localVoiceStatus', () => {
  const cases: {
    label: string;
    keys: KeysView | null;
    tools: ToolsView | null;
    expectedStatus: 'ready' | 'checking' | 'not_ready' | 'unknown';
    expectedShow: boolean;
  }[] = [
    {
      label: '0 saved keys + local voice tools not_ready shows card',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({ name: 'scenevoice-local', state: 'not_ready' }),
        makeTool({ name: 'local-http', state: 'not_ready' })
      ]),
      expectedStatus: 'not_ready',
      expectedShow: true
    },
    {
      label: 'saved key hides card even when local voice tools are not_ready',
      keys: makeKeys(['OPENROUTER_API_KEY']),
      tools: makeTools([makeTool({ name: 'scenevoice-local', state: 'not_ready' })]),
      expectedStatus: 'not_ready',
      expectedShow: false
    },
    {
      label: 'scenevoice-local ready with recognized pack + espeak_ready hides card',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({
          name: 'scenevoice-local',
          state: 'ready',
          available: true,
          espeak_ready: true,
          models: [makeModel({ pack: 'kokoro' })]
        })
      ]),
      expectedStatus: 'ready',
      expectedShow: false
    },
    {
      label: 'keyless Pocket-only install (requires_espeak: false, espeak_ready: false) hides card',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({
          name: 'scenevoice-local',
          state: 'ready',
          available: true,
          espeak_ready: false,
          models: [
            makeModel({
              id: 'pocket-tts',
              pack: 'pocket',
              model_type: 'pocket',
              speakers: [],
              default_speaker: null,
              supports_cloning: true,
              requires_espeak: false
            })
          ]
        })
      ]),
      expectedStatus: 'ready',
      expectedShow: false
    },
    {
      label: 'recognized pack with omitted requires_espeak fails closed when espeak_ready is false',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({
          name: 'scenevoice-local',
          state: 'ready',
          available: true,
          espeak_ready: false,
          models: [makeModel({ id: 'pocket-tts', pack: 'pocket', default_speaker: null })]
        })
      ]),
      expectedStatus: 'not_ready',
      expectedShow: true
    },
    {
      label: 'custom_model with requires_espeak: false hides card even when espeak_ready is false',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({
          name: 'scenevoice-local',
          state: 'ready',
          available: true,
          espeak_ready: false,
          models: [],
          custom_model: makeModel({ id: 'my-pocket', pack: null, default_speaker: null, requires_espeak: false })
        })
      ]),
      expectedStatus: 'ready',
      expectedShow: false
    },
    {
      label: 'custom_model with omitted requires_espeak fails closed when espeak_ready is false',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({
          name: 'scenevoice-local',
          state: 'ready',
          available: true,
          espeak_ready: false,
          models: [],
          custom_model: makeModel({ id: 'my-custom', pack: null })
        })
      ]),
      expectedStatus: 'not_ready',
      expectedShow: true
    },
    {
      label: 'scenevoice-local ready with custom_model + espeak_ready hides card',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({
          name: 'scenevoice-local',
          state: 'ready',
          available: true,
          espeak_ready: true,
          models: [],
          custom_model: makeModel({ id: 'my-custom', pack: null })
        })
      ]),
      expectedStatus: 'ready',
      expectedShow: false
    },
    {
      label: 'scenevoice-local ready with structured fields omitted falls back to ready',
      keys: makeKeys(),
      tools: makeTools([makeTool({ name: 'scenevoice-local', state: 'ready', available: true })]),
      expectedStatus: 'ready',
      expectedShow: false
    },
    {
      label: 'discovered third-party model with pack: null + espeak_ready + custom_model: null is not_ready',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({
          name: 'scenevoice-local',
          state: 'ready',
          available: true,
          espeak_ready: true,
          models: [makeModel({ id: 'third-party-voice', pack: null })],
          custom_model: null
        })
      ]),
      expectedStatus: 'not_ready',
      expectedShow: true
    },
    {
      label: 'ASR-only scenevoice-local does not hide card',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({
          name: 'scenevoice-local',
          state: 'ready',
          available: true,
          asr_ready: true,
          espeak_ready: false,
          models: []
        })
      ]),
      expectedStatus: 'not_ready',
      expectedShow: true
    },
    {
      label: 'local-http ready hides card',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({ name: 'scenevoice-local', state: 'not_ready' }),
        makeTool({ name: 'local-http', state: 'ready', available: true })
      ]),
      expectedStatus: 'ready',
      expectedShow: false
    },
    {
      label: 'local-http-asr ready alone does not hide card',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({ name: 'scenevoice-local', state: 'not_ready' }),
        makeTool({ name: 'local-http', state: 'not_ready' }),
        makeTool({ name: 'local-http-asr', state: 'ready', available: true })
      ]),
      expectedStatus: 'not_ready',
      expectedShow: true
    },
    {
      label: 'checking hides card to avoid flicker',
      keys: makeKeys(),
      tools: makeTools([
        makeTool({ name: 'scenevoice-local', state: 'checking' }),
        makeTool({ name: 'local-http', state: 'not_ready' })
      ]),
      expectedStatus: 'checking',
      expectedShow: false
    },
    {
      label: 'null keys fails closed',
      keys: null,
      tools: makeTools([makeTool({ name: 'scenevoice-local', state: 'not_ready' })]),
      expectedStatus: 'not_ready',
      expectedShow: false
    },
    {
      label: 'null tools fails closed',
      keys: makeKeys(),
      tools: null,
      expectedStatus: 'unknown',
      expectedShow: false
    }
  ];

  it.each(cases)('P1: $label', ({ keys, tools, expectedStatus, expectedShow }) => {
    expect(localVoiceStatus(tools)).toBe(expectedStatus);
    expect(showVoiceSetupCard(keys, tools)).toBe(expectedShow);
  });

  it('P1: STARTER_PACKS includes pocket', () => {
    expect(STARTER_PACKS.has('pocket')).toBe(true);
  });
});

describe('P1 showContinueToProjects', () => {
  const cases: {
    label: string;
    savedThisVisit: boolean;
    anySaved: boolean;
    zeroProjects: boolean;
    expected: boolean;
  }[] = [
    {
      label: 'saved this visit with a saved key shows CTA',
      savedThisVisit: true,
      anySaved: true,
      zeroProjects: false,
      expected: true
    },
    {
      label: 'zero projects with a saved key shows CTA',
      savedThisVisit: false,
      anySaved: true,
      zeroProjects: true,
      expected: true
    },
    {
      label: 'no saved keys hides CTA even if savedThisVisit is true (last key removed)',
      savedThisVisit: true,
      anySaved: false,
      zeroProjects: true,
      expected: false
    },
    {
      label: 'returning user with projects and no save this visit hides CTA',
      savedThisVisit: false,
      anySaved: true,
      zeroProjects: false,
      expected: false
    }
  ];

  it.each(cases)('P1: $label', ({ savedThisVisit, anySaved, zeroProjects, expected }) => {
    expect(showContinueToProjects(savedThisVisit, anySaved, zeroProjects)).toBe(expected);
  });
});

describe('P1 SSR rendering of VoiceSetupCard and KeysPanel', () => {
  it('P1: VoiceSetupCard renders tonal links to /tools, /keys, /try with no primary orange button', () => {
    const html = render(VoiceSetupCard).body;
    expect(html).toContain('href="/tools"');
    expect(html).toContain('href="/keys"');
    expect(html).toContain('href="/try"');
    expect(html).toContain('preset-tonal');
    expect(html).not.toContain('preset-filled-primary-500');
  });

  it('P1: KeysPanel renders local-voices callout and "Which do I need?" links without Skip for now or Google Cloud', () => {
    const model = makeLoadedKeysModel();
    const html = render(KeysPanel, {
      props: { model, showContinue: false, anyDraft: false }
    }).body;

    expect(html).toContain('href="/tools"');
    expect(html).toContain('href="/try"');
    expect(html).toContain('Which do I need?');
    expect(html).not.toContain('Skip for now');
    expect(html).not.toContain('Google Cloud');
    expect(html).not.toContain('Continue to Projects');
  });

  it('P1: KeysPanel renders Continue to Projects as primary when showContinue && !anyDraft, and downgrades to tonal when anyDraft', () => {
    const model = makeLoadedKeysModel(['OPENROUTER_API_KEY']);

    const primaryHtml = render(KeysPanel, {
      props: { model, showContinue: true, anyDraft: false }
    }).body;
    expect(primaryHtml).toMatch(/<a[^>]*href="\/"[^>]*preset-filled-primary-500[^>]*>Continue to Projects<\/a>/);
    expect(countMatches(primaryHtml, 'preset-filled-primary-500')).toBe(1);

    model.fields.DEEPGRAM_API_KEY.input = 'dg-draft';
    const tonalHtml = render(KeysPanel, {
      props: { model, showContinue: true, anyDraft: true }
    }).body;
    expect(tonalHtml).toMatch(/<a[^>]*href="\/"[^>]*preset-tonal[^>]*>Continue to Projects<\/a>/);
    expect(tonalHtml).not.toMatch(/<a[^>]*href="\/"[^>]*preset-filled-primary-500[^>]*>Continue to Projects<\/a>/);
    expect(countMatches(tonalHtml, 'preset-filled-primary-500')).toBe(1);
  });

  it('P1: KeysPanel with two simultaneous drafts has strictly 1 primary button while keeping both Save buttons enabled', () => {
    for (const showContinue of [false, true]) {
      const model = makeLoadedKeysModel(showContinue ? ['ELEVENLABS_API_KEY'] : []);
      model.fields.OPENROUTER_API_KEY.input = 'or-draft';
      model.fields.DEEPGRAM_API_KEY.input = 'dg-draft';

      const html = render(KeysPanel, {
        props: { model, showContinue, anyDraft: true }
      }).body;

      expect(countMatches(html, 'preset-filled-primary-500')).toBe(1);
      // Both filled rows' Save buttons must be enabled (no disabled attribute on them).
      const saveButtons = [...html.matchAll(/<button\b[^>]*>Save<\/button>/g)].map((m) => m[0]);
      expect(saveButtons).toHaveLength(3);
      const enabledSaves = saveButtons.filter((btn) => !/\bdisabled\b/.test(btn));
      expect(enabledSaves).toHaveLength(2);
    }
  });
});

describe('Security: paid call without confirm', () => {
  it('paid call without confirm: saveKeyWithCallback calls onsaved only when saved, and issues zero POST requests', async () => {
    const seen: { method: string; url: string }[] = [];
    let rejectNext = false;

    const fakeFetch = vi.fn(async (url: string, init: RequestInit = {}) => {
      const method = init.method ?? 'GET';
      seen.push({ method, url });
      if (method === 'PUT' && rejectNext) {
        return {
          ok: false,
          status: 400,
          json: async () => ({ error: { kind: 'bad_request', message: 'Rejected.' } })
        };
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          path: '/scratch/keys.env',
          keys: {
            ELEVENLABS_API_KEY: { saved: false },
            OPENROUTER_API_KEY: { saved: true },
            DEEPGRAM_API_KEY: { saved: false }
          },
          ignored_environment: []
        })
      };
    });
    vi.stubGlobal('fetch', fakeFetch);

    const model = new KeysModel();
    await model.load();

    // 1. Blank input -> ok: true, saved: [] -> onsaved NOT called
    const onBlank = vi.fn();
    model.fields.OPENROUTER_API_KEY.input = '   ';
    const blankResult = await saveKeyWithCallback(model, 'OPENROUTER_API_KEY', onBlank);
    expect(blankResult.ok).toBe(true);
    expect(blankResult.saved).toEqual([]);
    expect(onBlank).not.toHaveBeenCalled();

    // 2. Failed save -> ok: false -> onsaved NOT called
    const onFail = vi.fn();
    rejectNext = true;
    model.fields.OPENROUTER_API_KEY.input = 'or-bad-key';
    const failResult = await saveKeyWithCallback(model, 'OPENROUTER_API_KEY', onFail);
    expect(failResult.ok).toBe(false);
    expect(onFail).not.toHaveBeenCalled();

    // 3. Successful save -> ok: true, saved: ['OPENROUTER_API_KEY'] -> onsaved called once
    const onOk = vi.fn();
    rejectNext = false;
    model.fields.OPENROUTER_API_KEY.input = 'or-good-key';
    const okResult = await saveKeyWithCallback(model, 'OPENROUTER_API_KEY', onOk);
    expect(okResult.ok).toBe(true);
    expect(okResult.saved).toEqual(['OPENROUTER_API_KEY']);
    expect(onOk).toHaveBeenCalledTimes(1);

    // Zero POST calls (no /api/audition or /api/projects/.../jobs)
    const posts = seen.filter(
      (c) => c.method === 'POST' || c.url.includes('/api/audition') || /\/api\/projects\/[^/]+\/jobs/.test(c.url)
    );
    expect(posts).toEqual([]);
  });
});
