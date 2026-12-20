// Controller for the top-level /try page (WS73 slice C2): catalog load + polling while local tools are
// checking, VoiceModel selection, AuditionController wiring, and unmount cleanup.
import { api } from '$lib/api/client';
import { ApiError, FIXED_MESSAGE, NetworkError } from '$lib/api/errors';
import type { Catalog } from '$lib/api/types';
import { takePendingTryVoice } from '$lib/app.svelte';
import { customVoicesOf, isElevenLabsVoiceReady, providerOf, radioModels } from '$lib/voice/flow';
import { VoiceModel } from '$lib/voice/voice.svelte';
import { AuditionController, type AuditionDeps } from './controller.svelte';

function errorWords(error: unknown): string {
  return error instanceof ApiError || error instanceof NetworkError ? error.message : FIXED_MESSAGE;
}

export class TryController {
  readonly voice = new VoiceModel();
  readonly audition: AuditionController;
  catalog = $state.raw<Catalog | null>(null);
  problem = $state<string | null>(null);

  #alive = true;
  #visit = 0;
  #pollTimer: ReturnType<typeof setTimeout> | undefined;

  constructor(deps: AuditionDeps = {}) {
    this.audition = new AuditionController(() => this.catalog, () => this.voice, deps);
  }

  readonly activeModel = $derived(this.voice.resolvedModelId || this.voice.modelId);
  readonly activeSpec = $derived(this.catalog ? providerOf(this.catalog, this.activeModel) : null);

  #stale(visit: number): boolean {
    return !this.#alive || visit !== this.#visit;
  }

  mount(): () => void {
    this.#alive = true;
    const stopAudition = this.audition.mount();
    void this.load();
    return () => {
      this.#alive = false;
      this.#visit += 1;
      this.#stopPoll();
      stopAudition();
    };
  }

  async load(): Promise<void> {
    const visit = ++this.#visit;
    this.problem = null;
    try {
      const listed = await api.catalog();
      if (this.#stale(visit)) return;
      this.catalog = listed;
      this.voice.init(listed, 'all', radioModels(listed)[0]?.id ?? '');
      const pending = takePendingTryVoice();
      const matchedVoice = pending !== null ? customVoicesOf(listed).find((v) => v.slug === pending) : undefined;
      if (pending !== null && matchedVoice !== undefined) {
        const local = listed.providers.local;
        const localHttp = listed.providers.local_http;
        const elevenlabs = listed.providers.elevenlabs;
        const openrouter = listed.providers.openrouter;
        // 4-tier /voices -> /try handoff:
        // 1. Fresh ElevenLabs-linked voice + eleven_flash_v2_5 -> eleven_flash_v2_5 (clone)
        // 2. First ready local cloning model (local-pocket -> cloning local-custom -> ready local-http clone)
        // 3. fish-audio/s3-pro if present in openrouter.models
        // 4. Fallback: local-http (clone) if local_http exists, else keep initial model
        if (isElevenLabsVoiceReady(matchedVoice) && elevenlabs?.models.includes('eleven_flash_v2_5') === true) {
          this.voice.chooseModel(listed, 'eleven_flash_v2_5');
          this.voice.setModeForProvider('elevenlabs', 'clone', listed);
          this.voice.customVoiceSlug = pending;
        } else if (local?.installed?.['local-pocket'] === true) {
          this.voice.chooseModel(listed, 'local-pocket');
          this.voice.customVoiceSlug = pending;
        } else if (local?.installed?.['local-custom'] === true && local.cloning_by_model?.['local-custom'] === 'only') {
          this.voice.chooseModel(listed, 'local-custom');
          this.voice.customVoiceSlug = pending;
        } else if (localHttp?.installed?.['local-http'] === true) {
          this.voice.chooseModel(listed, 'local-http');
          this.voice.setModeForProvider('local_http', 'clone', listed);
          this.voice.customVoiceSlug = pending;
        } else if (openrouter?.models.includes('fish-audio/s3-pro') === true) {
          this.voice.chooseModel(listed, 'fish-audio/s3-pro');
          this.voice.customVoiceSlug = pending;
        } else if (localHttp !== undefined) {
          this.voice.chooseModel(listed, 'local-http');
          this.voice.setModeForProvider('local_http', 'clone', listed);
          this.voice.customVoiceSlug = pending;
        } else {
          this.voice.customVoiceSlug = pending;
        }
      }
      if (Object.values(listed.providers).some((spec) => spec.checking === true)) {
        this.#schedulePoll(visit);
      }
    } catch (error) {
      if (!this.#stale(visit)) this.problem = errorWords(error);
    }
  }

  #stopPoll(): void {
    if (this.#pollTimer !== undefined) {
      clearTimeout(this.#pollTimer);
      this.#pollTimer = undefined;
    }
  }

  #schedulePoll(visit: number): void {
    this.#stopPoll();
    if (this.#stale(visit)) return;
    this.#pollTimer = setTimeout(() => {
      this.#pollTimer = undefined;
      void this.#pollCatalog(visit);
    }, 750);
  }

  async #pollCatalog(visit: number): Promise<void> {
    if (this.#stale(visit)) return;
    try {
      const listed = await api.catalog();
      if (this.#stale(visit)) return;
      this.catalog = listed;
      this.voice.syncCatalog(listed);
      if (Object.values(listed.providers).some((spec) => spec.checking === true)) {
        this.#schedulePoll(visit);
      }
    } catch {
      if (!this.#stale(visit)) this.#schedulePoll(visit);
    }
  }
}
