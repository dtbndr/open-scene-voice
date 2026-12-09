// The Local tools model: loads tool readiness + settings, saves/removes settings, triggers re-checks, and polls while checking.
import { api } from './api/client';
import { ApiError, FIXED_MESSAGE, NetworkError } from './api/errors';
import type { ToolEntry, ToolPlatform, ToolSetting, ToolsView } from './api/types';

export const TOOL_SETTINGS_FOR: Record<string, readonly string[]> = {
  'whisper-cli': ['SCENEVOICE_WHISPER_MODEL'],
  piper: ['SCENEVOICE_PIPER_VOICES_DIR'],
  'local-http': ['SCENEVOICE_LOCAL_HTTP_URL', 'SCENEVOICE_LOCAL_HTTP_MODEL'],
  'scenevoice-hf-tts': ['SCENEVOICE_HF_TTS_MODEL']
};

export const TOOLS_WORDS = {
  title: 'Local tools',
  subtitle: 'SceneVoice uses tools you already installed on this computer. Nothing is downloaded or installed here.',
  checking: 'Checking…',
  ready: 'Ready',
  notReady: 'Not ready',
  checkAgain: 'Check again',
  save: 'Save',
  remove: 'Remove',
  pathLabel: 'Command:',
  pathLabels: {
    'local-http': 'Server:'
  } as Record<string, string>,
  fromEnv: 'From your terminal environment',
  fromFile: 'Saved in tools file',
  setupGuide: 'Setup guide',
  osLabel: 'Your computer',
  modelLabel: 'Starter model',
  copy: 'Copy',
  copied: 'Copied.',
  labels: {
    'whisper-cli': 'Line timing (whisper-cli)',
    piper: 'Piper voices (piper)',
    'local-http': 'Local HTTP voices (local-http)',
    'scenevoice-hf-tts': 'Hugging Face TTS (scenevoice-hf-tts)'
  } as Record<string, string>,
  settingLabels: {
    SCENEVOICE_WHISPER_MODEL: 'Whisper model file (SCENEVOICE_WHISPER_MODEL)',
    SCENEVOICE_PIPER_VOICES_DIR: 'Piper voices folder (SCENEVOICE_PIPER_VOICES_DIR)',
    SCENEVOICE_LOCAL_HTTP_URL: 'Server URL (SCENEVOICE_LOCAL_HTTP_URL)',
    SCENEVOICE_LOCAL_HTTP_MODEL: 'Model name, optional (SCENEVOICE_LOCAL_HTTP_MODEL)',
    SCENEVOICE_HF_TTS_MODEL: 'Hugging Face model (SCENEVOICE_HF_TTS_MODEL)'
  } as Record<string, string>
} as const;

function shownMessage(error: unknown): string {
  return error instanceof ApiError || error instanceof NetworkError ? error.message : FIXED_MESSAGE;
}

export function pathLabelFor(toolName: string): string {
  return TOOLS_WORDS.pathLabels[toolName] ?? TOOLS_WORDS.pathLabel;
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
