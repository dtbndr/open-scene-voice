// The Keys model (U12). `save` is the only place a key value leaves the page: one PUT body per name.
import { api } from './api/client';
import { ApiError, FIXED_MESSAGE, NetworkError } from './api/errors';
import { KEY_NAMES } from './api/types';
import type { KeyName, KeysView } from './api/types';

/** The order a multi-field save sends its PUTs. */
export const SEND_ORDER: readonly KeyName[] = ['ELEVENLABS_API_KEY', 'OPENROUTER_API_KEY', 'DEEPGRAM_API_KEY'];

/** Row labels for the Keys page and Keys dialog. */
export const KEY_LABELS: Record<KeyName, string> = {
  OPENROUTER_API_KEY: 'OpenRouter (Voice, Align, and Beats)',
  DEEPGRAM_API_KEY: 'Deepgram (Voice)',
  ELEVENLABS_API_KEY: 'ElevenLabs (Voice)'
};

/** Required ElevenLabs scoped-key permissions shown on `/keys` and in `KeysDialog`. */
export const ELEVENLABS_KEY_SCOPE_NOTE =
  'Scoped ElevenLabs keys need text_to_speech (voicing), voice_generation (Voice Design), and voices_write (saving, uploading, or deleting custom voices).';

export class KeyField {
  readonly name: KeyName;
  readonly secret = true;
  /** What the server says is saved; a secret's value is never known to the page. */
  saved = $state(false);
  /** The typed text: the one place a value lives before its PUT. */
  input = $state('');
  constructor(name: KeyName) {
    this.name = name;
  }
}

export interface SaveFailure {
  name: KeyName;
  message: string;
}

export interface SaveResult {
  ok: boolean;
  /** Names saved by this call, in the order sent. */
  saved: KeyName[];
  failed: SaveFailure | null;
}

/** Names in `needed` that the status says are not saved (the popup asks for exactly these). */
export function missingKeys(needed: readonly KeyName[], status: KeysView): KeyName[] {
  return needed.filter((name) => !status.keys[name]?.saved);
}

/** What a popup does after a save that stopped partway (item 15): ask and send only the names not yet saved, and clear
 * the typed text of every secret that was saved, so a saved secret is never held, asked for or sent again. */
export function afterPartialSave(asked: readonly KeyName[], saved: readonly KeyName[]): { ask: KeyName[]; clear: KeyName[] } {
  return {
    ask: asked.filter((name) => !saved.includes(name)),
    clear: asked.filter((name) => saved.includes(name))
  };
}

function shownMessage(error: unknown, typed: string): string {
  const message =
    error instanceof ApiError || error instanceof NetworkError ? error.message : FIXED_MESSAGE;
  // Defensive: a message that echoes what was typed is replaced, so the value never reaches the DOM.
  return typed !== '' && message.includes(typed) ? FIXED_MESSAGE : message;
}

export class KeysModel {
  fields = Object.fromEntries(KEY_NAMES.map((name) => [name, new KeyField(name)])) as Record<KeyName, KeyField>;
  loaded = $state(false);
  loadError = $state<string | null>(null);
  ignored = $state<string[]>([]);
  busy = $state(false);
  /** The last failed save, shown by the row it belongs to. Cleared when a new save starts. */
  error = $state<SaveFailure | null>(null);

  async load(): Promise<void> {
    try {
      this.adopt(await api.keys());
      this.loadError = null;
    } catch (error) {
      this.loadError = shownMessage(error, '');
    }
  }

  /** Take the server's status. Typed secrets and unsaved typed text are left alone. */
  private adopt(view: KeysView): void {
    this.ignored = view.ignored_environment;
    for (const name of KEY_NAMES) {
      const field = this.fields[name];
      const status = view.keys[name];
      field.saved = status?.saved === true;
    }
    this.loaded = true;
  }

  /** One PUT per filled name in send order; stops at the first failure and leaves earlier saves in place. */
  async save(names: readonly KeyName[]): Promise<SaveResult> {
    this.error = null;
    this.busy = true;
    const saved: KeyName[] = [];
    try {
      for (const name of SEND_ORDER.filter((candidate) => names.includes(candidate))) {
        const field = this.fields[name];
        const value = field.input.trim();
        if (value === '') continue;
        try {
          const view = await api.saveKey(name, value);
          if (field.secret) field.input = '';
          this.adopt(view);
          saved.push(name);
        } catch (error) {
          const failure = { name, message: shownMessage(error, value) };
          this.error = failure;
          return { ok: false, saved, failed: failure };
        }
      }
      return { ok: true, saved, failed: null };
    } finally {
      this.busy = false;
    }
  }

  async remove(name: KeyName): Promise<SaveResult> {
    this.error = null;
    this.busy = true;
    try {
      this.adopt(await api.removeKey(name));
      return { ok: true, saved: [], failed: null };
    } catch (error) {
      const failure = { name, message: shownMessage(error, '') };
      this.error = failure;
      return { ok: false, saved: [], failed: failure };
    } finally {
      this.busy = false;
    }
  }
}
