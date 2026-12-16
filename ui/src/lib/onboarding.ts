import { KEY_NAMES } from './api/types';
import type { KeyName, KeysView, StarterModel, ToolEntry, ToolsView } from './api/types';
import type { KeysModel, SaveResult } from './keys.svelte';

export const LOCAL_VOICE_TOOLS = ['scenevoice-local', 'local-http'] as const;

export const STARTER_PACKS = new Set(['kokoro', 'kitten', 'piper', 'pocket']);

export function anySavedKey(keys: KeysView | null): boolean {
  if (keys === null) return false;
  return KEY_NAMES.some((name) => keys.keys[name]?.saved === true);
}

function modelReady(model: StarterModel, espeakReady: boolean): boolean {
  return model.requires_espeak === false || espeakReady;
}

function voiceToolState(tool: ToolEntry): 'ready' | 'checking' | 'not_ready' {
  if (tool.name === 'scenevoice-local' && tool.state === 'ready') {
    const hasStructured =
      tool.espeak_ready !== undefined || tool.models !== undefined || tool.custom_model !== undefined;
    if (hasStructured) {
      const espeakReady = tool.espeak_ready === true;
      const hasReadyPack = (tool.models ?? []).some(
        (m) => m.pack !== null && STARTER_PACKS.has(m.pack) && modelReady(m, espeakReady)
      );
      const hasReadyCustom = tool.custom_model != null && modelReady(tool.custom_model, espeakReady);
      return hasReadyPack || hasReadyCustom ? 'ready' : 'not_ready';
    }
    return 'ready';
  }
  return tool.state;
}

export function localVoiceStatus(tools: ToolsView | null): 'ready' | 'checking' | 'not_ready' | 'unknown' {
  if (tools === null) return 'unknown';
  const voiceTools = tools.tools.filter((tool) =>
    (LOCAL_VOICE_TOOLS as readonly string[]).includes(tool.name)
  );
  const states = voiceTools.map(voiceToolState);
  if (states.includes('ready')) return 'ready';
  if (states.includes('checking')) return 'checking';
  return 'not_ready';
}

export function showVoiceSetupCard(keys: KeysView | null, tools: ToolsView | null): boolean {
  return keys !== null && tools !== null && !anySavedKey(keys) && localVoiceStatus(tools) === 'not_ready';
}

export function showContinueToProjects(savedThisVisit: boolean, anySaved: boolean, zeroProjects: boolean): boolean {
  return anySaved && (savedThisVisit || zeroProjects);
}

export async function saveKeyWithCallback(
  model: KeysModel,
  name: KeyName,
  onsaved?: () => void
): Promise<SaveResult> {
  const result = await model.save([name]);
  if (result.ok && result.saved.length > 0) {
    onsaved?.();
  }
  return result;
}
