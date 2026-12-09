// P1 tests for OS-aware Local tools guided setup recipes and ToolSetupGuide rendering.
import { describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { api } from '../src/lib/api/client';
import type { ToolsView } from '../src/lib/api/types';
import ToolSetupGuide from '../src/lib/components/ToolSetupGuide.svelte';
import {
  OS_OPTIONS,
  osKeyFromPlatform,
  osRecipeFor,
  recipeForTool,
  resolveVersion
} from '../src/lib/tool-setup';
import { TOOL_SETTINGS_FOR, ToolsModel } from '../src/lib/tools.svelte';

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
        { name: 'whisper-cli', state: 'not_ready', available: false, path: null, message: 'missing' },
        { name: 'scenevoice-hf-tts', state: 'not_ready', available: false, path: null, message: 'missing' }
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

    const hf = render(ToolSetupGuide, {
      props: { toolName: 'scenevoice-hf-tts', platform: { os: 'macos', arch: 'arm64' }, version: '0.5.0' }
    });
    expect(hf.body).toContain('mlx-community/Kokoro-82M-bf16');
    expect(hf.body).toContain('scenevoice_hf_tts-0.5.0-py3-none-any.whl');
    expect(hf.body).not.toMatch(/href\s*=\s*["']https?:/i);

    const whisperWin = render(ToolSetupGuide, {
      props: { toolName: 'whisper-cli', platform: { os: 'windows', arch: 'x64' }, version: '0.5.0' }
    });
    expect(whisperWin.body).toContain('whisper-bin-x64.zip');
    expect(whisperWin.body).not.toMatch(/href\s*=\s*["']https?:/i);
  });
});
