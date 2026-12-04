// The Local tools model: loads tool readiness + settings, saves/removes settings, triggers re-checks, and polls while checking.
import { api } from './api/client';
import { ApiError, FIXED_MESSAGE, NetworkError } from './api/errors';
import type { ToolEntry, ToolSetting, ToolsView } from './api/types';

export const TOOL_SETTING_FOR: Record<string, string> = {
  'whisper-cli': 'SCENEVOICE_WHISPER_MODEL',
  piper: 'SCENEVOICE_PIPER_VOICES_DIR',
  'mlx_audio.tts.generate': 'SCENEVOICE_QWEN_MODEL'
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
  fromEnv: 'From your terminal environment',
  fromFile: 'Saved in tools file',
  labels: {
    'whisper-cli': 'Line timing (whisper-cli)',
    piper: 'Piper voices (piper)',
    kokoro: 'Kokoro voices (kokoro)',
    'mlx_audio.tts.generate': 'Qwen voices (mlx_audio.tts.generate)'
  } as Record<string, string>,
  settingLabels: {
    SCENEVOICE_WHISPER_MODEL: 'Whisper model file (SCENEVOICE_WHISPER_MODEL)',
    SCENEVOICE_PIPER_VOICES_DIR: 'Piper voices folder (SCENEVOICE_PIPER_VOICES_DIR)',
    SCENEVOICE_QWEN_MODEL: 'Qwen model folder or repo ID (SCENEVOICE_QWEN_MODEL)'
  } as Record<string, string>
} as const;

function shownMessage(error: unknown): string {
  return error instanceof ApiError || error instanceof NetworkError ? error.message : FIXED_MESSAGE;
}

export class ToolsModel {
  tools = $state.raw<ToolEntry[]>([]);
  settings = $state.raw<ToolSetting[]>([]);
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

  settingFor(toolName: string): ToolSetting | undefined {
    const settingName = TOOL_SETTING_FOR[toolName];
    return settingName ? this.settings.find((entry) => entry.name === settingName) : undefined;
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

  #adopt(view: ToolsView, preserveInputs = true): void {
    const prevSettings = new Map(this.settings.map((s) => [s.name, s.value ?? '']));
    this.tools = view.tools;
    this.settings = view.settings;
    for (const setting of view.settings) {
      const current = this.inputs[setting.name];
      const prev = prevSettings.get(setting.name) ?? '';
      if (!preserveInputs || current === undefined || current === prev) {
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
      this.#adopt(await api.saveTool(settingName, value), false);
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
      this.#adopt(await api.removeTool(settingName), false);
    } catch (error) {
      this.error = { name: settingName, message: shownMessage(error) };
    } finally {
      this.busy = false;
    }
  }
}
