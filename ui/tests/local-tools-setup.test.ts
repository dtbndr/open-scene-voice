// P1 tests for OS-aware Local tools guided setup recipes and ToolSetupGuide rendering.
import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import type { ToolsView } from '../src/lib/api/types';
import LocalToolsPanel from '../src/lib/components/LocalToolsPanel.svelte';
import ToolSetupGuide from '../src/lib/components/ToolSetupGuide.svelte';
import VoiceDoneCard from '../src/lib/components/VoiceDoneCard.svelte';
import {
  OS_OPTIONS,
  osKeyFromPlatform,
  osRecipeFor,
  recipeForTool,
  resolveVersion
} from '../src/lib/tool-setup';
import { TOOL_SETTINGS_FOR, TOOLS_WORDS, ToolsModel, starterReadySummary } from '../src/lib/tools.svelte';
import ToolsPage from '../src/routes/tools/+page.svelte';

describe('Local tools guided setup recipes', () => {
  it('P1 maps platform equivalence classes, covers every local tool, and resolves {version} cleanly', () => {
    expect(osKeyFromPlatform({ os: 'macos', arch: 'arm64' })).toBe('macos-arm64');
    expect(osKeyFromPlatform({ os: 'macos', arch: 'x64' })).toBe('macos-x64');
    expect(osKeyFromPlatform({ os: 'linux', arch: 'x64' })).toBe('linux');
    expect(osKeyFromPlatform({ os: 'windows', arch: 'x64' })).toBe('windows');
    expect(osKeyFromPlatform(null)).toBe('linux');

    for (const toolName of Object.keys(TOOL_SETTINGS_FOR)) {
      const recipe = recipeForTool(toolName);
      expect(recipe, `missing recipe for ${toolName}`).not.toBeNull();
      const variantIds = recipe!.variants?.map((v) => v.id) ?? [undefined];
      for (const variantId of variantIds) {
        for (const os of OS_OPTIONS) {
          const resolved = osRecipeFor(recipe!, os.key, variantId);
          expect(resolved, `missing ${toolName}/${variantId ?? 'base'}/${os.key}`).not.toBeNull();
          for (const step of resolved!.osRecipe.steps) {
            expect(resolveVersion(step.text, '0.5.0')).not.toContain('{version}');
            if (step.command) {
              expect(resolveVersion(step.command, '0.5.0')).not.toContain('{version}');
            }
          }
        }
      }
    }
  });

  it('P1 ToolsModel adopts platform/version and ToolSetupGuide renders OS-tailored commands without external links', async () => {
    const view: ToolsView = {
      path: '/tmp/tools.env',
      tools: [
        { name: 'local-http', state: 'not_ready', available: false, path: null, message: 'missing' }
      ],
      settings: [],
      platform: { os: 'macos', arch: 'arm64' },
      version: '0.5.0'
    };
    const spy = vi.spyOn(api, 'tools').mockResolvedValue(view);
    const model = new ToolsModel();
    await model.load();
    expect(model.platform).toEqual({ os: 'macos', arch: 'arm64' });
    expect(model.version).toBe('0.5.0');
    spy.mockRestore();

    const mac = render(ToolSetupGuide, {
      props: { toolName: 'local-http', platform: { os: 'macos', arch: 'arm64' }, version: '0.5.0' }
    });
    expect(mac.body).toContain('mlx_audio.server');
    expect(mac.body).toContain('SCENEVOICE_LOCAL_HTTP_URL');
    expect(mac.body).not.toMatch(/href\s*=\s*["']https?:/i);

    const win = render(ToolSetupGuide, {
      props: { toolName: 'local-http', platform: { os: 'windows', arch: 'x64' }, version: '0.5.0' }
    });
    expect(win.body).toContain('Kokoro-FastAPI');
    expect(win.body).not.toMatch(/href\s*=\s*["']https?:/i);

    const asrRecipe = recipeForTool('local-http-asr');
    expect(asrRecipe).not.toBeNull();
    expect(asrRecipe!.summary).toContain('POST /v1/audio/transcriptions');
    expect(asrRecipe!.note).toMatch(/no saved API keys/i);
    expect(asrRecipe!.note).toContain('POST /v1/audio/transcriptions');
    for (const os of OS_OPTIONS) {
      const resolved = osRecipeFor(asrRecipe!, os.key);
      expect(resolved, `missing local-http-asr/${os.key}`).not.toBeNull();
      expect(resolved!.osRecipe.webSaveHint).toContain('SCENEVOICE_LOCAL_HTTP_URL');
    }

    const asrMac = render(ToolSetupGuide, {
      props: { toolName: 'local-http-asr', platform: { os: 'macos', arch: 'arm64' }, version: '0.5.0' }
    });
    expect(asrMac.body).toContain('SCENEVOICE_LOCAL_HTTP_ASR_URL');
    expect(asrMac.body).toContain('SCENEVOICE_LOCAL_HTTP_URL');
    expect(asrMac.body).toContain('POST /v1/audio/transcriptions');
    expect(asrMac.body).not.toMatch(/href\s*=\s*["']https?:/i);
  });

  it('P1 tool-recipes defines scenevoice-local with Kokoro/Kitten/Piper/Pocket flavours, POSIX && and PowerShell 5.1 commands interpolated with {version}', () => {
    const starter = recipeForTool('scenevoice-local');
    expect(starter).not.toBeNull();
    expect(starter!.variants?.map((v) => v.id)).toEqual(['kokoro', 'kitten', 'piper', 'pocket']);
    expect(starter!.note).toBeTruthy();

    for (const variant of starter!.variants!) {
      for (const os of OS_OPTIONS) {
        const resolved = osRecipeFor(starter!, os.key, variant.id);
        expect(resolved, `missing scenevoice-local/${variant.id}/${os.key}`).not.toBeNull();
        const cmd = resolved!.osRecipe.steps.map((s) => s.command).find(Boolean) ?? '';
        expect(cmd).toContain('{version}');
        const rendered = resolveVersion(cmd, '0.6.0');
        expect(rendered).toContain(
          'https://github.com/dtbndr/open-scene-voice/releases/download/v0.6.0/scenevoice_local-0.6.0-py3-none-any.whl'
        );
        expect(rendered).toContain(`--voice-pack ${variant.id}`);
        if (os.key === 'windows') {
          expect(rendered).toContain('; if ($?) {');
          expect(rendered).not.toContain('&&');
        } else {
          expect(rendered).toContain('&&');
        }
      }
    }
  });

  it('P1 Local tools page uses owner-approved subtitle and ToolSetupGuide supports open state without empty trailing list item', () => {
    const expectedSubtitle =
      'SceneVoice does not install tools itself. Run a setup command in your terminal, then click Check again.';
    expect(TOOLS_WORDS.subtitle).toBe(expectedSubtitle);
    const page = render(ToolsPage);
    expect(page.body).toContain(expectedSubtitle);

    const openGuide = render(ToolSetupGuide, {
      props: { toolName: 'scenevoice-local', platform: { os: 'macos', arch: 'arm64' }, version: '0.6.0', open: true } as never
    });
    expect(openGuide.body).toMatch(/<details[^>]*\bopen\b/);
    expect(openGuide.body).toContain('Kokoro');
    expect(openGuide.body).toContain('Kitten');
    expect(openGuide.body).toContain('Piper');
    expect(openGuide.body).not.toMatch(/<li>\s*<p>\s*<\/p>\s*<\/li>/);
  });

  it('P1 LocalToolsPanel renders Main starter card (open setup when not ready, collapsed + ready summary when ready) and collapsed/auto-open drawers', async () => {
    const baseView = (overrides?: Partial<ToolsView>): ToolsView => ({
      path: '/tmp/tools.env',
      platform: { os: 'macos', arch: 'arm64' },
      version: '0.6.0',
      tools: [
        {
          name: 'scenevoice-local',
          state: 'not_ready',
          available: false,
          path: null,
          message: 'scenevoice-local was not found on PATH',
          models: [],
          espeak_ready: false,
          asr_ready: false,
          custom_model: null,
          custom_error: null
        },
        { name: 'local-http', state: 'not_ready', available: false, path: null, message: null },
        { name: 'local-http-asr', state: 'not_ready', available: false, path: null, message: null }
      ],
      settings: [
        { name: 'SCENEVOICE_LOCAL_TTS_MODEL', value: null, source: null, problem: null },
        { name: 'SCENEVOICE_LOCAL_HTTP_URL', value: null, source: null, problem: null },
        { name: 'SCENEVOICE_LOCAL_HTTP_MODEL', value: null, source: null, problem: null },
        { name: 'SCENEVOICE_LOCAL_HTTP_ASR_URL', value: null, source: null, problem: null },
        { name: 'SCENEVOICE_LOCAL_HTTP_ASR_MODEL', value: null, source: null, problem: null }
      ],
      ...overrides
    });

    const renderView = async (view: ToolsView): Promise<{ html: string; model: ToolsModel }> => {
      const spy = vi.spyOn(api, 'tools').mockResolvedValue(view);
      const model = new ToolsModel();
      try {
        await model.load();
      } finally {
        spy.mockRestore();
      }
      return { html: render(LocalToolsPanel, { props: { model } }).body, model };
    };

    // 1. Not ready default: starter setup open, custom model collapsed, Advanced drawer collapsed.
    const notReady = await renderView(baseView());
    expect(notReady.html).not.toContain('preset-filled-primary-500');
    expect(notReady.html).toContain('Local starter (scenevoice-local)');
    expect(notReady.html).toContain('Not ready');
    expect(notReady.html).toContain('Check again');
    expect(notReady.html).toContain('Kokoro (recommended)');
    expect(notReady.html).toContain('Kitten (lightweight)');
    expect(notReady.html).toContain('Piper (extra languages)');
    expect(notReady.html).toContain('scenevoice_local-0.6.0-py3-none-any.whl');
    expect(notReady.html).toMatch(/data-testid="local-starter-card"[\s\S]*?<details[^>]*\bopen\b/);
    expect(notReady.html).toMatch(/<details(?![^>]*\bopen\b)[^>]*data-testid="custom-model-drawer"/);
    expect(notReady.html).toMatch(/<details(?![^>]*\bopen\b)[^>]*data-testid="advanced-local-http-drawer"/);
    expect(notReady.html).toContain('Advanced: Local HTTP server (external TTS / ASR)');

    // 2. Ready starter: command path + ready summary (packs + speaker counts + Whisper base.en), setup collapsed.
    const ready = await renderView(
      baseView({
        tools: [
          {
            name: 'scenevoice-local',
            state: 'ready',
            available: true,
            path: '/usr/local/bin/scenevoice-local',
            message: null,
            models: [
              { id: 'kokoro-en-v0_19', pack: 'kokoro', model_type: 'kokoro', speakers: ['af_heart', 'af_bella'], default_speaker: 'af_heart' },
              { id: 'vits-piper-en_US-lessac-medium', pack: 'piper', model_type: 'vits', speakers: ['default'], default_speaker: 'default' }
            ],
            espeak_ready: true,
            asr_ready: true,
            custom_model: null,
            custom_error: null
          },
          { name: 'local-http', state: 'not_ready', available: false, path: null, message: null },
          { name: 'local-http-asr', state: 'not_ready', available: false, path: null, message: null }
        ]
      })
    );
    expect(ready.html).toContain('/usr/local/bin/scenevoice-local');
    expect(ready.html).toContain('Kokoro (2 speakers)');
    expect(ready.html).toContain('Piper (1 speaker)');
    expect(ready.html).toContain('Whisper base.en line timing');
    const starterSection = ready.html.slice(
      ready.html.indexOf('data-testid="local-starter-card"'),
      ready.html.indexOf('data-testid="custom-model-drawer"')
    );
    expect(starterSection).not.toMatch(/<details[^>]*\bopen\b/);

    // 3. Auto-open custom model drawer when SCENEVOICE_LOCAL_TTS_MODEL is set or has a problem, and Advanced when SCENEVOICE_LOCAL_HTTP_* is set.
    const autoOpen = await renderView(
      baseView({
        settings: [
          { name: 'SCENEVOICE_LOCAL_TTS_MODEL', value: '/models/my-voice', source: 'tools file', problem: null },
          { name: 'SCENEVOICE_LOCAL_HTTP_URL', value: 'http://127.0.0.1:8000', source: 'tools file', problem: null },
          { name: 'SCENEVOICE_LOCAL_HTTP_MODEL', value: null, source: null, problem: null },
          { name: 'SCENEVOICE_LOCAL_HTTP_ASR_URL', value: null, source: null, problem: null },
          { name: 'SCENEVOICE_LOCAL_HTTP_ASR_MODEL', value: null, source: null, problem: null }
        ]
      })
    );
    expect(autoOpen.html).toMatch(/<details[^>]*\bopen\b[^>]*data-testid="custom-model-drawer"/);
    expect(autoOpen.html).toMatch(/<details[^>]*\bopen\b[^>]*data-testid="advanced-local-http-drawer"/);
    expect(autoOpen.html).toContain('Remove');

    // 4. Save and Remove wire to PUT/DELETE /api/tools/SCENEVOICE_LOCAL_TTS_MODEL.
    const saveSpy = vi.spyOn(api, 'saveTool').mockResolvedValue(baseView());
    const removeSpy = vi.spyOn(api, 'removeTool').mockResolvedValue(baseView());
    try {
      autoOpen.model.inputs['SCENEVOICE_LOCAL_TTS_MODEL'] = '/models/custom';
      await autoOpen.model.save('SCENEVOICE_LOCAL_TTS_MODEL');
      expect(saveSpy).toHaveBeenCalledWith('SCENEVOICE_LOCAL_TTS_MODEL', '/models/custom');
      await autoOpen.model.remove('SCENEVOICE_LOCAL_TTS_MODEL');
      expect(removeSpy).toHaveBeenCalledWith('SCENEVOICE_LOCAL_TTS_MODEL');
    } finally {
      saveSpy.mockRestore();
      removeSpy.mockRestore();
    }
  });

  it('P1 WS76: VoiceDoneCard uses WCAG-checked text-success-800-200 icon class', () => {
    const html = render(VoiceDoneCard, {
      props: { settings: { model: 'local-kokoro', voice: 'af_heart', instruction: null }, voiced: 3, reviewHref: '/projects/demo/review' }
    }).body;
    expect(html).toContain('text-success-800-200');
    expect(html).not.toContain('text-success-700-300');
  });

  it('P1 starterReadySummary shows Pocket (voice cloning) when model.supports_cloning is true', () => {
    const summary = starterReadySummary({
      name: 'scenevoice-local',
      state: 'ready',
      available: true,
      path: '/usr/local/bin/scenevoice-local',
      message: null,
      models: [
        {
          id: 'pocket-tts',
          pack: 'pocket',
          model_type: 'pocket',
          speakers: [],
          default_speaker: null,
          supports_cloning: true,
          requires_espeak: false
        }
      ],
      espeak_ready: false,
      asr_ready: true
    });
    expect(summary).toBe('Pocket (voice cloning) · Whisper base.en line timing');
  });
});
