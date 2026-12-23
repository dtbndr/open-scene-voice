// Audition controller (WS73): local 1-click synthesis, hosted key-check + confirmation dialog,
// matching replay (IC1), mounted/visit stale-response guard (IC2), and shared player ordinal 0.
import { api } from '$lib/api/client';
import { ApiError, FIXED_MESSAGE, NetworkError } from '$lib/api/errors';
import type {
  AudioSettings,
  AuditionCheckResponse,
  AuditionFailure,
  AuditionRequest,
  AuditionResponse,
  Catalog,
  KeyName
} from '$lib/api/types';
import { jobs } from '$lib/app.svelte';
import { missingKeys } from '$lib/keys.svelte';
import { player, type Player } from '$lib/player.svelte';
import { providerName, voiceFailureView, type ProviderName, type VoiceFailureView } from '$lib/voice/failure';
import {
  OPENROUTER_CUSTOM_SENTINEL, isChecking, isLocal, isOpenRouterModelId,
  isValidDeepgramVoice, localNotReady, neededKeys, providerOf
} from '$lib/voice/flow';
import type { VoiceModel } from '$lib/voice/voice.svelte';
import { AUDITION_MAX_CHARS, AUDITION_ORDINAL, DEFAULT_SAMPLE_TEXT, codePointLength } from './sample';

export type AuditionPhase = 'idle' | 'popup' | 'confirming' | 'synthesizing' | 'failed';
export interface AuditionSnapshot {
  text: string;
  characters: number;
  model: string;
  voice: string;
  instruction?: string;
  unsupportedTags: readonly string[];
  pauseRequests: number;
}
export interface AuditionDeps {
  player?: Player;
  jobsBusy?: () => boolean;
  locked?: () => AudioSettings | null;
}

function errorWords(error: unknown): string {
  return error instanceof ApiError || error instanceof NetworkError ? error.message : FIXED_MESSAGE;
}

export class AuditionController {
  text = $state(DEFAULT_SAMPLE_TEXT);
  phase = $state<AuditionPhase>('idle');
  popupMissing = $state.raw<KeyName[]>([]);
  confirmSnapshot = $state.raw<AuditionSnapshot | null>(null);
  failure = $state.raw<AuditionFailure | null>(null);
  failedModel = $state('');
  lastDurationS = $state<number | null>(null);
  checkingKeys = $state(false);

  #notice = $state<string | null>(null);
  #noticeSignature = $state<string | null>(null);
  #lastAudioUrl = $state<string | null>(null);
  #lastSignature = $state<string | null>(null);
  #visit = 0;
  #alive = true;
  #dirty = false;

  readonly #getCatalog: () => Catalog | null;
  readonly #getVoice: () => VoiceModel;
  readonly #player: Player;
  readonly #jobsBusy: () => boolean;
  readonly #getLocked: () => AudioSettings | null;

  constructor(getCatalog: () => Catalog | null, getVoice: () => VoiceModel, deps: AuditionDeps = {}) {
    this.#getCatalog = getCatalog;
    this.#getVoice = getVoice;
    this.#player = deps.player ?? player;
    this.#jobsBusy = deps.jobsBusy ?? (() => jobs.active);
    this.#getLocked = deps.locked ?? (() => null);
  }

  get catalog(): Catalog | null { return this.#getCatalog(); }
  get voice(): VoiceModel { return this.#getVoice(); }
  get locked(): AudioSettings | null { return this.#getLocked(); }

  readonly activeModel = $derived(this.locked?.model || this.voice.resolvedModelId);
  readonly activeSpec = $derived(this.catalog ? providerOf(this.catalog, this.locked?.model || this.voice.modelId) : null);
  readonly activeVoice = $derived(
    this.locked !== null ? (this.locked.voice ?? '').trim() : this.catalog !== null ? this.voice.voiceFor(this.catalog) : ''
  );
  readonly activeInstruction = $derived.by((): string | undefined => {
    if (this.activeSpec?.accepts_instruction !== true) return undefined;
    const trimmed = (this.locked !== null ? (this.locked.instruction ?? '') : this.voice.style).trim();
    return trimmed === '' ? undefined : trimmed;
  });

  readonly charCount = $derived(codePointLength(this.text));
  readonly overLimit = $derived(this.charCount > AUDITION_MAX_CHARS);
  readonly local = $derived(isLocal(this.activeSpec));
  readonly checking = $derived(isChecking(this.activeSpec));
  readonly notReady = $derived(localNotReady(this.activeSpec, this.activeModel));

  readonly modelReady = $derived(
    this.locked !== null
      ? Boolean(this.locked.model)
      : this.voice.modelId === OPENROUTER_CUSTOM_SENTINEL
        ? isOpenRouterModelId(this.voice.customOpenRouterModel.trim())
        : this.voice.modelId !== ''
  );
  readonly voiceReady = $derived.by(() => {
    if (this.locked !== null) return this.activeVoice !== '';
    if (this.catalog === null || this.activeVoice === '') return false;
    return this.activeSpec?.id === 'deepgram' ? isValidDeepgramVoice(this.voice.modelId, this.activeVoice) : true;
  });

  get busy(): boolean {
    return this.phase === 'synthesizing' || this.checkingKeys;
  }

  get canPlay(): boolean {
    return (
      this.catalog !== null &&
      this.modelReady &&
      this.voiceReady &&
      !this.checking &&
      !this.notReady &&
      !this.checkingKeys &&
      this.text.trim() !== '' &&
      !this.overLimit &&
      this.phase !== 'synthesizing' &&
      !this.#jobsBusy()
    );
  }

  readonly currentSignature = $derived(
    JSON.stringify([this.text, this.activeModel, this.activeVoice, this.activeInstruction ?? ''])
  );
  get notice(): string | null {
    return this.#notice !== null && this.#noticeSignature === this.currentSignature ? this.#notice : null;
  }
  get lastAudioUrl(): string | null {
    return this.#lastAudioUrl !== null && this.#lastSignature === this.currentSignature ? this.#lastAudioUrl : null;
  }
  get lastSignature(): string | null { return this.lastAudioUrl !== null ? this.#lastSignature : null; }
  get isPlaying(): boolean {
    return this.lastAudioUrl !== null && this.#player.ordinal === AUDITION_ORDINAL && this.#player.playing;
  }
  get isLoaded(): boolean { return this.#player.ordinal === AUDITION_ORDINAL; }

  readonly failedProvider = $derived<ProviderName>(
    providerName(this.catalog ? providerOf(this.catalog, this.failedModel || this.activeModel) : null)
  );
  readonly failureView = $derived<VoiceFailureView | null>(
    this.failure ? voiceFailureView(this.failure, this.failedProvider, 'audition') : null
  );

  #stale(visit: number): boolean { return !this.#alive || visit !== this.#visit; }
  #clearClip(): void {
    this.#lastAudioUrl = null;
    this.#lastSignature = null;
    this.lastDurationS = null;
  }
  #setNotice(message: string): void {
    this.#notice = message;
    this.#noticeSignature = this.currentSignature;
  }
  #clearNotice(): void {
    this.#notice = null;
    this.#noticeSignature = null;
  }
  #buildSnapshot(unsupportedTags: readonly string[] = [], pauseRequests = 1): AuditionSnapshot {
    const snap: AuditionSnapshot = {
      text: this.text,
      characters: codePointLength(this.text),
      model: this.activeModel,
      voice: this.activeVoice,
      unsupportedTags: Object.freeze([...unsupportedTags]),
      pauseRequests
    };
    if (this.activeInstruction !== undefined) snap.instruction = this.activeInstruction;
    return snap;
  }

  setText(next: string): void {
    this.#dirty = true;
    if (next !== this.text) {
      this.text = next;
      this.#clearClip();
      this.#clearNotice();
    }
  }

  /** Prefill sample text from a project script without clobbering user edits. */
  prefill(next: string): void {
    if (this.#dirty || next === this.text) return;
    this.text = next;
    this.#clearClip();
    this.#clearNotice();
  }

  /** Reset state for a new project visit (IC2): invalidates in-flight responses and stops ordinal 0 only. */
  reset(nextText = DEFAULT_SAMPLE_TEXT): void {
    this.#visit += 1;
    this.#dirty = false;
    this.phase = 'idle';
    this.popupMissing = [];
    this.confirmSnapshot = null;
    this.failure = null;
    this.failedModel = '';
    this.#clearNotice();
    this.checkingKeys = false;
    this.#clearClip();
    this.text = nextText;
    if (this.#player.ordinal === AUDITION_ORDINAL) this.#player.stop();
  }

  /** Clear cached clip and stale notice whenever text, model, voice, or style diverges from their signature. */
  syncSignature(): void {
    if (this.#lastSignature !== null && this.#lastSignature !== this.currentSignature) this.#clearClip();
    if (this.#noticeSignature !== null && this.#noticeSignature !== this.currentSignature) this.#clearNotice();
  }

  /** Lifecycle mount: returns teardown that invalidates in-flight responses, clears transient UI state, and stops ordinal 0 only. */
  mount(): () => void {
    this.#alive = true;
    return () => {
      this.#alive = false;
      this.#visit += 1;
      if (this.phase === 'synthesizing' || this.phase === 'popup' || this.phase === 'confirming') {
        this.phase = 'idle';
      }
      this.popupMissing = [];
      this.confirmSnapshot = null;
      this.checkingKeys = false;
      if (this.#player.ordinal === AUDITION_ORDINAL) this.#player.stop();
    };
  }

  async play(): Promise<void> {
    this.syncSignature();
    if (!this.canPlay || this.phase === 'popup' || this.phase === 'confirming') return;

    // IC1: matching replay drives player.toggle(0, lastAudioUrl) with zero POST and zero dialog.
    const cachedUrl = this.lastAudioUrl;
    if (cachedUrl !== null) {
      this.#player.toggle(AUDITION_ORDINAL, cachedUrl, { onerror: () => this.#clearClip() });
      return;
    }

    this.#clearNotice();
    this.failure = null;
    if (this.local) {
      await this.#synthesize(this.#buildSnapshot());
      return;
    }

    // Hosted model: check markup and keys in parallel, then block invalid markup inline
    // before opening MissingKeyPopup or AuditionConfirmDialog (never post directly).
    const visit = ++this.#visit;
    const checkedText = this.text;
    const checkedModel = this.activeModel;
    this.checkingKeys = true;
    let missing: KeyName[];
    let check: AuditionCheckResponse;
    try {
      const [keys, checkResult] = await Promise.all([
        api.keys(),
        api.checkAudition({ text: checkedText, model: checkedModel })
      ]);
      missing = missingKeys(neededKeys(this.activeSpec), keys);
      check = checkResult;
    } catch (error) {
      if (!this.#stale(visit)) this.#setNotice(errorWords(error));
      return;
    } finally {
      if (!this.#stale(visit)) this.checkingKeys = false;
    }
    if (
      this.#stale(visit) ||
      !this.canPlay ||
      this.local ||
      this.text !== checkedText ||
      this.activeModel !== checkedModel
    ) {
      return;
    }
    if (!check.ok) {
      this.#setNotice(check.message);
      return;
    }
    if (missing.length > 0) {
      this.popupMissing = missing;
      this.phase = 'popup';
    } else {
      this.confirmSnapshot = this.#buildSnapshot(check.unsupported_tags, check.pause_requests);
      this.phase = 'confirming';
    }
  }

  /** MissingKeyPopup.onsaved: re-check markup, freeze warnings into snapshot, and open AuditionConfirmDialog; never posts directly. */
  async afterPopup(): Promise<void> {
    this.popupMissing = [];
    this.phase = 'idle';
    if (!this.canPlay || this.local) return;

    const visit = ++this.#visit;
    const checkedText = this.text;
    const checkedModel = this.activeModel;
    this.#clearNotice();
    this.checkingKeys = true;
    let check: AuditionCheckResponse;
    try {
      check = await api.checkAudition({ text: checkedText, model: checkedModel });
    } catch (error) {
      if (!this.#stale(visit)) this.#setNotice(errorWords(error));
      return;
    } finally {
      if (!this.#stale(visit)) this.checkingKeys = false;
    }
    if (
      this.#stale(visit) ||
      !this.canPlay ||
      this.local ||
      this.text !== checkedText ||
      this.activeModel !== checkedModel
    ) {
      return;
    }
    if (!check.ok) {
      this.#setNotice(check.message);
      return;
    }
    this.confirmSnapshot = this.#buildSnapshot(check.unsupported_tags, check.pause_requests);
    this.phase = 'confirming';
  }

  dismissPopup(): void { this.popupMissing = []; this.phase = 'idle'; }
  dismissConfirm(): void { this.confirmSnapshot = null; this.phase = 'idle'; }

  /** The only place a hosted audition posts POST /api/audition: AuditionConfirmDialog's Play sample button. */
  async confirm(): Promise<void> {
    if (this.phase !== 'confirming' || this.confirmSnapshot === null) return;
    const snap = this.confirmSnapshot;
    this.confirmSnapshot = null;
    await this.#synthesize(snap);
  }

  async tryAgain(): Promise<void> {
    this.failure = null;
    this.phase = 'idle';
    await this.play();
  }

  dismissFailure(): void { this.failure = null; this.phase = 'idle'; }
  stop(): void { if (this.#player.ordinal === AUDITION_ORDINAL) this.#player.stop(); }

  async #synthesize(snap: AuditionSnapshot): Promise<void> {
    const visit = ++this.#visit;
    this.phase = 'synthesizing';
    this.#clearNotice();
    this.failure = null;
    this.failedModel = snap.model;

    const body: AuditionRequest = {
      text: snap.text,
      model: snap.model,
      voice: snap.voice,
      confirm: { characters: snap.characters, model: snap.model },
      ...(snap.instruction !== undefined ? { instruction: snap.instruction } : {})
    };

    let response: AuditionResponse;
    try {
      response = await api.audition(body);
    } catch (error) {
      if (this.#stale(visit)) return;
      this.phase = 'idle';
      this.#setNotice(errorWords(error));
      return;
    }

    // IC2: ignore late response after unmount or newer visit.
    if (this.#stale(visit)) return;

    if (response.ok) {
      this.phase = 'idle';
      this.#lastAudioUrl = response.audio_url;
      this.#lastSignature = JSON.stringify([snap.text, snap.model, snap.voice, snap.instruction ?? '']);
      this.lastDurationS = response.duration_s;
      // IC1: every newly synthesized clip MUST call player.start(0, url), never player.toggle.
      this.#player.start(AUDITION_ORDINAL, response.audio_url, { onerror: () => this.#clearClip() });
      return;
    }

    if (response.failure.kind === 'missing_key') {
      this.popupMissing = neededKeys(this.catalog ? providerOf(this.catalog, snap.model) : null);
      this.phase = 'popup';
      return;
    }
    this.failure = response.failure;
    this.phase = 'failed';
  }
}
