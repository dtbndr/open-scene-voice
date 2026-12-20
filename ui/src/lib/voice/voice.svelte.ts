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
  isElevenLabsVoiceReady,
  isOpenRouterModelId,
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
  /** Per-provider dual-mode state (`preset` vs `clone`) and Voice Library slug. */
  providerModes = $state<Record<string, 'preset' | 'clone'>>({});
  customVoiceSlug = $state('');
  style = $state('');
  /** The server's or the page's words for a refused or failed step. */
  notice = $state<string | null>(null);

  /** Legacy alias delegating to `providerModes['local_http']`. */
  get localHttpMode(): 'preset' | 'clone' {
    return this.modeForProvider('local_http');
  }

  set localHttpMode(value: 'preset' | 'clone') {
    this.setModeForProvider('local_http', value);
  }

  /** Resolved model ID: trimmed custom OpenRouter slug when the sentinel radio is selected, otherwise `modelId`. */
  get resolvedModelId(): string {
    return this.modelId === OPENROUTER_CUSTOM_SENTINEL ? this.customOpenRouterModel.trim() : this.modelId;
  }

  /** Effective model ID for cloning checks: resolved OpenRouter slug when valid, otherwise `modelId`. */
  get effectiveModelId(): string {
    return this.modelId === OPENROUTER_CUSTOM_SENTINEL && isOpenRouterModelId(this.resolvedModelId)
      ? this.resolvedModelId
      : this.modelId;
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
    this.providerModes = {};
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
    if (after.id === 'elevenlabs' && this.modeForProvider('elevenlabs') === 'clone') {
      this.#selectElevenLabsCustomVoice(catalog);
    }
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
    const spec = providerOf(catalog, this.modelId);
    if (!customVoices.some((v) => v.slug === this.customVoiceSlug)) {
      const onElevenLabsClone = spec?.id === 'elevenlabs' && this.modeForProvider('elevenlabs') === 'clone';
      this.customVoiceSlug = onElevenLabsClone
        ? (customVoices.find(isElevenLabsVoiceReady)?.slug ?? customVoices[0]?.slug ?? '')
        : (customVoices[0]?.slug ?? '');
    }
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

  modeForProvider(specId: string): 'preset' | 'clone' {
    return this.providerModes[specId] ?? 'preset';
  }

  setModeForProvider(specId: string, mode: 'preset' | 'clone', catalog?: Catalog): void {
    this.providerModes[specId] = mode;
    if (specId === 'elevenlabs' && mode === 'clone' && catalog !== undefined) {
      this.#selectElevenLabsCustomVoice(catalog);
    }
  }

  #selectElevenLabsCustomVoice(catalog: Catalog): void {
    const customVoices = customVoicesOf(catalog);
    const current = customVoices.find((v) => v.slug === this.customVoiceSlug);
    if (current !== undefined && isElevenLabsVoiceReady(current)) return;
    const ready = customVoices.find(isElevenLabsVoiceReady);
    if (ready !== undefined) {
      this.customVoiceSlug = ready.slug;
      return;
    }
    if (current === undefined) {
      this.customVoiceSlug = customVoices[0]?.slug ?? '';
    }
  }

  /** Blocker reason when a cloning model's selected custom voice is missing, not linked to ElevenLabs, or out of sync. */
  customVoiceBlockReason(catalog: Catalog): 'missing' | 'not_linked' | 'out_of_sync' | null {
    const spec = providerOf(catalog, this.modelId);
    if (spec === null) return null;
    const cloningMode = cloningModeFor(spec, this.effectiveModelId);
    const usingCustom = cloningMode === 'only' || (cloningMode === 'both' && this.modeForProvider(spec.id) === 'clone');
    if (!usingCustom) return null;
    const slug = this.customVoiceSlug.trim();
    const match = slug === '' ? undefined : customVoicesOf(catalog).find((v) => v.slug === slug);
    if (match === undefined) return 'missing';
    if (spec.id === 'elevenlabs') {
      if (match.elevenlabs == null) return 'not_linked';
      if (match.elevenlabs.stale) return 'out_of_sync';
    }
    return null;
  }

  /** Inline guidance when a dual-mode preset voice starts with the reserved `custom:` prefix. */
  presetVoiceError(catalog: Catalog): string | null {
    const spec = providerOf(catalog, this.modelId);
    if (spec === null || cloningModeFor(spec, this.effectiveModelId) !== 'both' || this.modeForProvider(spec.id) !== 'preset') {
      return null;
    }
    const raw =
      voicesForModel(spec, this.modelId) === null
        ? this.freeFormVoice(freeFormKey(spec.id, this.modelId))
        : this.geminiVoice;
    return raw.trim().startsWith('custom:') ? VOICE_WORDS.reservedCustomPrefix : null;
  }

  /** The voice that would be sent for the chosen model; empty means none chosen yet or blocked. */
  voiceFor(catalog: Catalog): string {
    const spec = providerOf(catalog, this.modelId);
    const cloningMode = cloningModeFor(spec, this.effectiveModelId);
    if (cloningMode === 'only' || (cloningMode === 'both' && spec !== null && this.modeForProvider(spec.id) === 'clone')) {
      if (this.customVoiceBlockReason(catalog) !== null) return '';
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
