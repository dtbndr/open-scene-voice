// The voice model: the phase of the start flow plus the choice fields. The rules live in `flow.ts` (pure). The fields are
// page-local and never stored; no secret is held here.
import type { Catalog } from '../api/types';
import { defaultVoice, providerOf, transition, type VoiceAction, type VoiceMode, type VoicePhase } from './flow';

export class VoiceModel {
  phase = $state.raw<VoicePhase>({ phase: 'choose' });
  mode = $state<VoiceMode>('all');
  /** "Start again" was pressed on a fully voiced project. */
  again = $state(false);
  modelId = $state('');
  /** A dropdown voice name, plus per-provider free-form voices (e.g. ElevenLabs ID, Local HTTP voice) so switching keeps what was typed. */
  geminiVoice = $state('Leda');
  freeFormVoices = $state<Record<string, string>>({});
  language = $state('');
  style = $state('');
  /** The server's or the page's words for a refused or failed step. */
  notice = $state<string | null>(null);

  /** Back to a fresh choice view: called when the project changes, never carries a phase over. */
  reset(): void {
    this.phase = { phase: 'choose' };
    this.again = false;
    this.notice = null;
  }

  /** Defaults from the catalog, set once per project visit. */
  init(catalog: Catalog, mode: VoiceMode, firstModel: string): void {
    this.mode = mode;
    this.modelId = firstModel;
    this.language = catalog.default_language;
    this.style = '';
    this.freeFormVoices = {};
    const names = providerOf(catalog, firstModel)?.voices ?? Object.values(catalog.providers).flatMap((spec) => spec.voices ?? []);
    this.geminiVoice = defaultVoice(names);
  }

  /** Pick a model. Only a change of PROVIDER touches the voice, and only when the current name is not in the new list
   * (a model change inside one provider keeps the chosen voice; HF TTS Kokoro voices start on af_heart, Gemini on Leda). */
  chooseModel(catalog: Catalog, modelId: string): void {
    const before = providerOf(catalog, this.modelId);
    const after = providerOf(catalog, modelId);
    this.modelId = modelId;
    if (after !== before && after?.voices && !after.voices.includes(this.geminiVoice)) this.geminiVoice = defaultVoice(after.voices);
  }

  /** Sync dropdown voice when catalog polling discovers speakers, without clobbering a valid user choice. */
  syncCatalog(catalog: Catalog): void {
    const spec = providerOf(catalog, this.modelId);
    if (spec?.voices && spec.voices.length > 0 && !spec.voices.includes(this.geminiVoice)) {
      this.geminiVoice = defaultVoice(spec.voices);
    }
  }

  /** Per-provider free-form voice value for providers whose catalog `voices` is null. */
  freeFormVoice(specId: string): string {
    return this.freeFormVoices[specId] ?? '';
  }

  setFreeFormVoice(specId: string, value: string): void {
    this.freeFormVoices[specId] = value;
  }

  /** The voice that would be sent for the chosen model; empty means none chosen yet. */
  voiceFor(catalog: Catalog): string {
    const spec = providerOf(catalog, this.modelId);
    return (spec !== null && spec.voices === null ? this.freeFormVoice(spec.id) : this.geminiVoice).trim();
  }

  send(action: VoiceAction): void {
    this.phase = transition(this.phase, action);
  }
}
