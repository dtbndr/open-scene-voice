// The Local tools model: loads tool readiness + settings, saves/removes settings, triggers re-checks, and polls while checking.
import { api } from './api/client';
import { ApiError, FIXED_MESSAGE, NetworkError } from './api/errors';
import type { ToolEntry, ToolPlatform, ToolSetting, ToolsView } from './api/types';

export const TOOL_SETTINGS_FOR: Record<string, readonly string[]> = {
  'scenevoice-local': ['SCENEVOICE_LOCAL_TTS_MODEL'],
  'local-http': [
    'SCENEVOICE_LOCAL_HTTP_URL',
    'SCENEVOICE_LOCAL_HTTP_MODEL',
    'SCENEVOICE_LOCAL_HTTP_DESIGN_URL',
    'SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL'
  ],
  'local-http-asr': ['SCENEVOICE_LOCAL_HTTP_ASR_URL', 'SCENEVOICE_LOCAL_HTTP_ASR_MODEL']
};

export const TOOLS_WORDS = {
  title: 'Local tools',
  subtitle: 'SceneVoice does not install tools itself. Run a setup command in your terminal, then click Check again.',
  checking: 'Checking…',
  ready: 'Ready',
  notReady: 'Not ready',
  checkAgain: 'Check again',
  save: 'Save',
  remove: 'Remove',
  pathLabel: 'Command:',
  pathLabels: {
    'local-http': 'Server:',
    'local-http-asr': 'Server:'
  } as Record<string, string>,
  fromEnv: 'From your terminal environment',
  fromFile: 'Saved in tools file',
  setupGuide: 'Setup guide',
  addPackSummary: 'Add another voice pack or reinstall',
  customModelSummary: 'Custom voice folder (optional)',
  advancedSummary: 'Advanced: Local HTTP server (external TTS / ASR)',
  osLabel: 'Your computer',
  modelLabel: 'Voice pack',
  copy: 'Copy',
  copied: 'Copied.',
  labels: {
    'scenevoice-local': 'Local starter (scenevoice-local)',
    'local-http': 'Local HTTP voices (local-http)',
    'local-http-asr': 'Local HTTP line timing (local-http-asr)'
  } as Record<string, string>,
  settingLabels: {
    SCENEVOICE_LOCAL_TTS_MODEL: 'Custom ONNX voice folder or pack name (SCENEVOICE_LOCAL_TTS_MODEL)',
    SCENEVOICE_LOCAL_HTTP_URL: 'Server URL (SCENEVOICE_LOCAL_HTTP_URL)',
    SCENEVOICE_LOCAL_HTTP_MODEL: 'Model name, optional (SCENEVOICE_LOCAL_HTTP_MODEL)',
    SCENEVOICE_LOCAL_HTTP_DESIGN_URL:
      'VoiceDesign server URL, optional — falls back to SCENEVOICE_LOCAL_HTTP_URL (SCENEVOICE_LOCAL_HTTP_DESIGN_URL)',
    SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL: 'VoiceDesign model name, optional (SCENEVOICE_LOCAL_HTTP_DESIGN_MODEL)',
    SCENEVOICE_LOCAL_HTTP_ASR_URL: 'Server URL, optional — falls back to SCENEVOICE_LOCAL_HTTP_URL (SCENEVOICE_LOCAL_HTTP_ASR_URL)',
    SCENEVOICE_LOCAL_HTTP_ASR_MODEL: 'Model name, optional (SCENEVOICE_LOCAL_HTTP_ASR_MODEL)'
  } as Record<string, string>
} as const;

const PACK_DISPLAY_NAMES: Record<string, string> = {
  kokoro: 'Kokoro',
  kitten: 'Kitten',
  piper: 'Piper',
  pocket: 'Pocket'
};

function shownMessage(error: unknown): string {
  return error instanceof ApiError || error instanceof NetworkError ? error.message : FIXED_MESSAGE;
}

export function pathLabelFor(toolName: string): string {
  return TOOLS_WORDS.pathLabels[toolName] ?? TOOLS_WORDS.pathLabel;
}

export function starterReadySummary(tool: ToolEntry): string | null {
  if (tool.state !== 'ready') return null;
  const parts: string[] = [];
  const seen = new Set<string>();
  const listed = [...(tool.models ?? []), ...(tool.custom_model ? [tool.custom_model] : [])];
  for (const model of listed) {
    if (seen.has(model.id)) continue;
    seen.add(model.id);
    const label = (model.pack && PACK_DISPLAY_NAMES[model.pack]) || model.id;
    if (model.supports_cloning === true) {
      parts.push(`${label} (voice cloning)`);
    } else {
      const count = model.speakers.length;
      parts.push(`${label} (${count} ${count === 1 ? 'speaker' : 'speakers'})`);
    }
  }
  if (tool.asr_ready) {
    parts.push('Whisper base.en line timing');
  }
  return parts.length > 0 ? parts.join(' · ') : null;
}

export function shouldOpenCustomModel(tool: ToolEntry | null, settings: readonly ToolSetting[]): boolean {
  if (tool?.custom_error && tool.custom_error.trim() !== '') return true;
  const setting = settings.find((entry) => entry.name === 'SCENEVOICE_LOCAL_TTS_MODEL');
  if (!setting) return false;
  return (
    (setting.value !== null && setting.value.trim() !== '') ||
    (setting.problem !== null && setting.problem.trim() !== '')
  );
}

export function shouldOpenAdvanced(settings: readonly ToolSetting[]): boolean {
  return settings.some(
    (entry) =>
      entry.name.startsWith('SCENEVOICE_LOCAL_HTTP_') &&
      ((entry.value !== null && entry.value.trim() !== '') ||
        (entry.problem !== null && entry.problem.trim() !== ''))
  );
}

export class ToolsModel {
  tools = $state.raw<ToolEntry[]>([]);
  settings = $state.raw<ToolSetting[]>([]);
  platform = $state<ToolPlatform | null>(null);
  version = $state('');
  inputs = $state<Record<string, string>>({});
  loaded = $state(false);
  loadError = $state<string | null>(null);
  busy = $state(false);
  error = $state<{ name: string; message: string } | null>(null);
  #alive = true;
  #pollTimer: ReturnType<typeof setTimeout> | undefined;

  get anyChecking(): boolean {
    return this.tools.some((tool) => tool.state === 'checking');
  }

  get starterTool(): ToolEntry | null {
    return this.tools.find((tool) => tool.name === 'scenevoice-local') ?? null;
  }

  get advancedTools(): ToolEntry[] {
    return this.tools.filter((tool) => tool.name !== 'scenevoice-local');
  }

  settingsFor(toolName: string): ToolSetting[] {
    const names = TOOL_SETTINGS_FOR[toolName] ?? [];
    return names
      .map((name) => this.settings.find((entry) => entry.name === name))
      .filter((entry): entry is ToolSetting => entry !== undefined);
  }

  async load(): Promise<void> {
    this.#alive = true;
    try {
      this.#adopt(await api.tools());
      this.loadError = null;
    } catch (error) {
      this.loadError = shownMessage(error);
    }
  }

  stop(): void {
    this.#alive = false;
    this.#stopPoll();
  }

  #stopPoll(): void {
    if (this.#pollTimer !== undefined) {
      clearTimeout(this.#pollTimer);
      this.#pollTimer = undefined;
    }
  }

  #schedulePoll(): void {
    this.#stopPoll();
    if (!this.#alive || !this.anyChecking) return;
    this.#pollTimer = setTimeout(() => {
      this.#pollTimer = undefined;
      void this.#pollOnce();
    }, 750);
  }

  async #pollOnce(): Promise<void> {
    if (!this.#alive) return;
    try {
      this.#adopt(await api.tools());
    } catch {
      if (this.#alive && this.anyChecking) this.#schedulePoll();
    }
  }

  #adopt(view: ToolsView, resetName?: string): void {
    const prevSettings = new Map(this.settings.map((s) => [s.name, s.value ?? '']));
    this.tools = view.tools;
    this.settings = view.settings;
    if (view.platform) this.platform = view.platform;
    if (view.version) this.version = view.version;
    for (const setting of view.settings) {
      const current = this.inputs[setting.name];
      const prev = prevSettings.get(setting.name) ?? '';
      if (setting.name === resetName || current === undefined || current === prev) {
        this.inputs[setting.name] = setting.value ?? '';
      }
    }
    this.loaded = true;
    if (this.anyChecking) this.#schedulePoll();
    else this.#stopPoll();
  }

  async check(toolName?: string): Promise<void> {
    this.error = null;
    this.busy = true;
    try {
      this.#adopt(await api.checkTools(toolName));
    } catch (error) {
      this.error = { name: toolName ?? '', message: shownMessage(error) };
    } finally {
      this.busy = false;
    }
  }

  async save(settingName: string): Promise<void> {
    const value = (this.inputs[settingName] ?? '').trim();
    this.error = null;
    this.busy = true;
    try {
      this.#adopt(await api.saveTool(settingName, value), settingName);
    } catch (error) {
      this.error = { name: settingName, message: shownMessage(error) };
    } finally {
      this.busy = false;
    }
  }

  async remove(settingName: string): Promise<void> {
    this.error = null;
    this.busy = true;
    try {
      this.#adopt(await api.removeTool(settingName), settingName);
    } catch (error) {
      this.error = { name: settingName, message: shownMessage(error) };
    } finally {
      this.busy = false;
    }
  }
}
