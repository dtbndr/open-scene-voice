// The voice model: the phase of the start flow plus the choice fields. The rules live in `flow.ts` (pure). The fields are
// page-local and never stored; no secret is held here.
import type { Catalog } from '../api/types';
import {
  OPENROUTER_CUSTOM_SENTINEL,
  VOICE_WORDS,
  cloningModeFor,
  customVoicesOf,
  defaultVoice,
  defaultVoiceForModel,
  freeFormKey,
  providerOf,
  transition,
  voicesForModel,
  type VoiceAction,
  type VoiceMode,
  type VoicePhase
} from './flow';

export class VoiceModel {
  phase = $state.raw<VoicePhase>({ phase: 'choose' });
  mode = $state<VoiceMode>('all');
  /** "Start again" was pressed on a fully voiced project. */
  again = $state(false);
  modelId = $state('');
  customOpenRouterModel = $state('');
  /** A dropdown voice name, plus per-provider free-form voices (e.g. ElevenLabs ID, Local HTTP voice) so switching keeps what was typed. */
  geminiVoice = $state('Leda');
  freeFormVoices = $state<Record<string, string>>({});
  /** Independent dual-mode state for local-http (`Server voice` vs `Cloned voice`) and Voice Library slug. */
  localHttpMode = $state<'preset' | 'clone'>('preset');
  customVoiceSlug = $state('');
  style = $state('');
  /** The server's or the page's words for a refused or failed step. */
  notice = $state<string | null>(null);

  /** Resolved model ID: trimmed custom OpenRouter slug when the sentinel radio is selected, otherwise `modelId`. */
  get resolvedModelId(): string {
    return this.modelId === OPENROUTER_CUSTOM_SENTINEL ? this.customOpenRouterModel.trim() : this.modelId;
  }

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
    this.customOpenRouterModel = '';
    this.style = '';
    this.freeFormVoices = {};
    this.localHttpMode = 'preset';
    this.customVoiceSlug = customVoicesOf(catalog)[0]?.slug ?? '';
    const spec = providerOf(catalog, firstModel);
    const firstCloningOnly = cloningModeFor(spec, firstModel) === 'only';
    const names = firstCloningOnly ? null : voicesForModel(spec, firstModel);
    this.geminiVoice =
      names !== null
        ? defaultVoiceForModel(spec, firstModel)
        : defaultVoice(
            Object.values(catalog.providers).flatMap((p) => [
              ...(p.voices ?? []),
              ...Object.entries(p.voices_by_model ?? {})
                .filter(([mid]) => cloningModeFor(p, mid) !== 'only')
                .flatMap(([, list]) => list)
            ])
          );
  }

  /** Pick a model. Preserves the chosen dropdown voice only when the target model's voice list includes it; otherwise resets to that model's default. */
  chooseModel(catalog: Catalog, modelId: string): void {
    this.modelId = modelId;
    const after = providerOf(catalog, modelId);
    if (after === null) return;
    if (cloningModeFor(after, modelId) === 'only') return;
    const nextVoices = voicesForModel(after, modelId);
    if (nextVoices === null) return;
    if (!nextVoices.includes(this.geminiVoice)) {
      this.geminiVoice = defaultVoiceForModel(after, modelId);
    }
  }

  /** Sync dropdown voice (and hidden default starter model after checking) when catalog polling completes, without clobbering a valid user choice. */
  syncCatalog(catalog: Catalog): void {
    const customVoices = customVoicesOf(catalog);
    if (!customVoices.some((v) => v.slug === this.customVoiceSlug)) {
      this.customVoiceSlug = customVoices[0]?.slug ?? '';
    }
    const spec = providerOf(catalog, this.modelId);
    if (spec === null) return;
    if (spec.id === 'local' && spec.checking !== true && spec.installed?.[this.modelId] !== true) {
      const firstReady = spec.models.find((id) => spec.installed?.[id] === true);
      if (firstReady !== undefined) {
        this.modelId = firstReady;
        if (cloningModeFor(spec, firstReady) !== 'only') {
          this.geminiVoice = defaultVoiceForModel(spec, firstReady);
        }
        return;
      }
    }
    if (cloningModeFor(spec, this.modelId) === 'only') return;
    const voices = voicesForModel(spec, this.modelId);
    if (voices !== null && voices.length > 0 && !voices.includes(this.geminiVoice)) {
      this.geminiVoice = defaultVoiceForModel(spec, this.modelId);
    }
  }

  /** Per-provider free-form voice value for providers whose catalog `voices` is null. */
  freeFormVoice(specId: string): string {
    return this.freeFormVoices[specId] ?? '';
  }

  setFreeFormVoice(specId: string, value: string): void {
    this.freeFormVoices[specId] = value;
  }

  /** Inline guidance when a dual-mode (`local-http`) server preset starts with the reserved `custom:` prefix. */
  presetVoiceError(catalog: Catalog): string | null {
    const spec = providerOf(catalog, this.modelId);
    if (spec === null || cloningModeFor(spec, this.modelId) !== 'both' || this.localHttpMode !== 'preset') {
      return null;
    }
    const raw =
      voicesForModel(spec, this.modelId) === null
        ? this.freeFormVoice(freeFormKey(spec.id, this.modelId))
        : this.geminiVoice;
    return raw.trim().startsWith('custom:') ? VOICE_WORDS.reservedCustomPrefix : null;
  }

  /** The voice that would be sent for the chosen model; empty means none chosen yet. */
  voiceFor(catalog: Catalog): string {
    const spec = providerOf(catalog, this.modelId);
    const cloningMode = cloningModeFor(spec, this.modelId);
    if (cloningMode === 'only' || (cloningMode === 'both' && this.localHttpMode === 'clone')) {
      const slug = this.customVoiceSlug.trim();
      return slug === '' ? '' : `custom:${slug}`;
    }
    if (this.presetVoiceError(catalog) !== null) return '';
    return (spec !== null && voicesForModel(spec, this.modelId) === null ? this.freeFormVoice(freeFormKey(spec.id, this.modelId)) : this.geminiVoice).trim();
  }

  send(action: VoiceAction): void {
    this.phase = transition(this.phase, action);
  }
}
