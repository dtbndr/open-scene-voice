// Voices workspace controller (WS79 slice C): manages library list, upload/record/design drafts,
// shared player playback with activeAudioKey gating, delete confirmation, and /try handoff.
import { goto } from '$app/navigation';
import { api, voiceAudioUrl } from '$lib/api/client';
import { ApiError, FIXED_MESSAGE, NetworkError } from '$lib/api/errors';
import type {
  VoiceCreateRequest,
  VoiceDesignRequest,
  VoiceDesignResponse,
  VoiceDesignStatus,
  VoiceRecord
} from '$lib/api/types';
import { jobs, setPendingTryVoice } from '$lib/app.svelte';
import { player, type Player } from '$lib/player.svelte';
import {
  VOICE_SLUG_RE,
  decodeAndEncodeMonoWav16,
  slugifyVoiceName,
  type EncodedVoiceAudio
} from './audio';
import { VoiceRecorder } from './recorder.svelte';

export const VOICE_DRAFT_ORDINAL = -1;
export const VOICE_LIBRARY_ORDINAL = -2;

export type VoiceAddMode = 'upload' | 'record' | 'design';
export type VoiceDesignPreview = Extract<VoiceDesignResponse, { ok: true }>;

export interface VoicesControllerDeps {
  player?: Player;
  recorder?: VoiceRecorder;
  jobsBusy?: () => boolean;
  navigate?: (path: string) => void | Promise<void>;
  decode?: typeof decodeAndEncodeMonoWav16;
}

function errorWords(error: unknown): string {
  return error instanceof ApiError || error instanceof NetworkError ? error.message : FIXED_MESSAGE;
}

function stemFromFilename(filename: string): string {
  return filename.replace(/\.[^.]+$/, '').trim();
}

/** Read the selected file from an `<input type="file">` and immediately clear `value` so re-selecting the same path fires `onchange`. */
export function takeSelectedFile(input: { files: ArrayLike<File> | null; value: string }): File | null {
  const file = input.files?.[0] ?? null;
  input.value = '';
  return file;
}

export class VoicesController {
  voices = $state.raw<VoiceRecord[]>([]);
  design = $state.raw<VoiceDesignStatus | null>(null);
  loading = $state(true);
  loadError = $state<string | null>(null);

  mode = $state<VoiceAddMode>('upload');
  name = $state('');
  slug = $state('');
  transcript = $state('');

  uploadClip = $state.raw<EncodedVoiceAudio | null>(null);
  uploadFileName = $state<string | null>(null);
  uploadError = $state<string | null>(null);
  uploading = $state(false);

  readonly recorder: VoiceRecorder;

  designPrompt = $state('');
  designText = $state('');
  designModel = $state('');
  designing = $state(false);
  designPreview = $state.raw<VoiceDesignPreview | null>(null);
  designError = $state<string | null>(null);

  saving = $state(false);
  saveError = $state<string | null>(null);
  saveNotice = $state<string | null>(null);

  deleteTarget = $state.raw<VoiceRecord | null>(null);
  deleting = $state(false);
  deleteError = $state<string | null>(null);

  activeAudioKey = $state<string | null>(null);

  #slugManual = false;
  #loadGen = 0;
  #uploadGen = 0;
  #designGen = 0;
  #saveGen = 0;
  #deleteGen = 0;
  #alive = true;

  readonly #player: Player;
  readonly #jobsBusy: () => boolean;
  readonly #navigate: (path: string) => void | Promise<void>;
  readonly #decode: typeof decodeAndEncodeMonoWav16;

  constructor(deps: VoicesControllerDeps = {}) {
    this.#player = deps.player ?? player;
    this.recorder = deps.recorder ?? new VoiceRecorder();
    this.#jobsBusy = deps.jobsBusy ?? (() => jobs.active);
    this.#navigate = deps.navigate ?? ((path) => goto(path));
    this.#decode = deps.decode ?? decodeAndEncodeMonoWav16;
  }

  get jobsBusy(): boolean {
    return this.#jobsBusy();
  }

  get slugValid(): boolean {
    return VOICE_SLUG_RE.test(this.slug.trim());
  }

  get slugError(): string | null {
    const trimmed = this.slug.trim();
    if (trimmed === '') return null;
    return this.slugValid ? null : 'Use lowercase letters, numbers, and hyphens (e.g. warm-narrator).';
  }

  get activeDraftUrl(): string | null {
    if (this.mode === 'upload') return this.uploadClip?.blobUrl ?? null;
    if (this.mode === 'record') return this.recorder.clip?.blobUrl ?? null;
    return this.designPreview?.audio_url ?? null;
  }

  get canDesign(): boolean {
    return (
      !this.designing &&
      !this.saving &&
      !this.#jobsBusy() &&
      this.design?.configured === true &&
      this.designPrompt.trim() !== ''
    );
  }

  get canSave(): boolean {
    if (this.saving || this.uploading || this.designing || this.#jobsBusy() || !this.slugValid) {
      return false;
    }
    if (this.mode === 'upload') return this.uploadClip !== null;
    if (this.mode === 'record') return this.recorder.clip !== null;
    return this.designPreview !== null;
  }

  get isDraftPlaying(): boolean {
    const url = this.activeDraftUrl;
    return (
      url !== null &&
      this.#player.ordinal === VOICE_DRAFT_ORDINAL &&
      this.activeAudioKey === `draft:${url}` &&
      this.#player.playing
    );
  }

  isVoicePlaying(slug: string): boolean {
    return (
      this.#player.ordinal === VOICE_LIBRARY_ORDINAL &&
      this.activeAudioKey === `voice:${slug}` &&
      this.#player.playing
    );
  }

  #stopDraftPlayback(): void {
    if (this.#player.ordinal === VOICE_DRAFT_ORDINAL) {
      this.#player.stop();
      if (this.activeAudioKey?.startsWith('draft:')) {
        this.activeAudioKey = null;
      }
    }
  }

  #revokeUploadClip(): void {
    if (this.uploadClip) {
      URL.revokeObjectURL(this.uploadClip.blobUrl);
      this.uploadClip = null;
      this.uploadFileName = null;
    }
  }

  #toggleOrStart(ordinal: number, url: string, targetKey: string): void {
    const onerror = () => {
      if (this.activeAudioKey === targetKey) this.activeAudioKey = null;
    };
    if (this.#player.ordinal === ordinal && this.activeAudioKey === targetKey) {
      this.#player.toggle(ordinal, url, { onerror });
      return;
    }
    this.activeAudioKey = targetKey;
    this.#player.start(ordinal, url, { onerror });
  }

  mount(): () => void {
    this.#alive = true;
    void this.load();
    return () => {
      this.#alive = false;
      this.#loadGen += 1;
      this.#uploadGen += 1;
      this.#designGen += 1;
      this.#saveGen += 1;
      this.#deleteGen += 1;
      this.loading = false;
      this.uploading = false;
      this.designing = false;
      this.saving = false;
      this.deleting = false;
      this.recorder.dispose();
      this.#revokeUploadClip();
      if (this.#player.ordinal === VOICE_DRAFT_ORDINAL || this.#player.ordinal === VOICE_LIBRARY_ORDINAL) {
        this.#player.stop();
      }
      this.activeAudioKey = null;
    };
  }

  async load(): Promise<void> {
    const gen = ++this.#loadGen;
    this.loading = true;
    this.loadError = null;
    try {
      const view = await api.voices();
      if (!this.#alive || gen !== this.#loadGen) return;
      this.voices = view.voices;
      this.design = view.design;
    } catch (error) {
      if (!this.#alive || gen !== this.#loadGen) return;
      this.loadError = errorWords(error);
    } finally {
      if (gen === this.#loadGen) this.loading = false;
    }
  }

  setMode(next: VoiceAddMode): void {
    if (next === this.mode) return;
    this.#stopDraftPlayback();
    this.mode = next;
    this.saveError = null;
    this.saveNotice = null;
  }

  setName(next: string): void {
    this.name = next;
    this.saveError = null;
    if (!this.#slugManual) {
      this.slug = slugifyVoiceName(next);
    }
  }

  setSlug(next: string): void {
    this.slug = next;
    this.saveError = null;
    this.#slugManual = true;
  }

  setTranscript(next: string): void {
    this.transcript = next;
    this.saveError = null;
  }

  async handleFile(file: File | null): Promise<void> {
    const gen = ++this.#uploadGen;
    this.uploadError = null;
    this.saveError = null;
    this.saveNotice = null;
    this.#stopDraftPlayback();
    this.#revokeUploadClip();
    if (!file) {
      this.uploading = false;
      return;
    }

    this.uploading = true;
    try {
      const decoded = await this.#decode(file, { trimAutoStop: false });
      if (!this.#alive || gen !== this.#uploadGen) {
        URL.revokeObjectURL(decoded.blobUrl);
        return;
      }
      this.uploadClip = decoded;
      this.uploadFileName = file.name;
      if (this.name.trim() === '') {
        const stem = stemFromFilename(file.name);
        if (stem !== '') this.setName(stem);
      }
    } catch (error) {
      if (!this.#alive || gen !== this.#uploadGen) return;
      this.uploadError = error instanceof Error && error.message ? error.message : 'Could not decode audio file.';
    } finally {
      if (gen === this.#uploadGen) this.uploading = false;
    }
  }

  clearUpload(): void {
    this.#uploadGen += 1;
    this.uploading = false;
    this.#stopDraftPlayback();
    this.#revokeUploadClip();
    this.uploadError = null;
  }

  async generateDesign(): Promise<void> {
    this.designError = null;
    this.saveError = null;
    this.saveNotice = null;
    const prompt = this.designPrompt.replace(/\s+/g, ' ').trim();
    if (prompt === '' || this.designing || this.#jobsBusy()) return;

    this.#stopDraftPlayback();
    const gen = ++this.#designGen;
    this.designing = true;

    const body: VoiceDesignRequest = { prompt };
    const trimmedText = this.designText.replace(/\s+/g, ' ').trim();
    if (trimmedText !== '') body.text = trimmedText;
    const trimmedModel = this.designModel.replace(/\s+/g, ' ').trim();
    if (trimmedModel !== '') body.model = trimmedModel;

    try {
      const response = await api.designVoice(body);
      if (!this.#alive || gen !== this.#designGen) return;
      if (response.ok) {
        this.designPreview = response;
      } else {
        this.designError = response.failure.message;
      }
    } catch (error) {
      if (!this.#alive || gen !== this.#designGen) return;
      this.designError = errorWords(error);
    } finally {
      if (gen === this.#designGen) this.designing = false;
    }
  }

  clearDesignPreview(): void {
    this.#designGen += 1;
    this.designing = false;
    this.#stopDraftPlayback();
    this.designPreview = null;
    this.designError = null;
  }

  async saveVoice(): Promise<void> {
    this.saveError = null;
    this.saveNotice = null;
    if (!this.canSave) return;

    const slug = this.slug.trim();
    const trimmedName = this.name.trim();
    const trimmedTranscript = this.transcript.trim();

    let body: VoiceCreateRequest;
    if (this.mode === 'upload' || this.mode === 'record') {
      const clip = this.mode === 'upload' ? this.uploadClip : this.recorder.clip;
      if (!clip) return;
      body = {
        slug,
        ...(trimmedName !== '' ? { name: trimmedName } : {}),
        source: this.mode,
        wav_base64: clip.wavBase64,
        ...(trimmedTranscript !== '' ? { transcript: trimmedTranscript } : {}),
        force: false
      };
    } else {
      if (!this.designPreview) return;
      body = {
        slug,
        ...(trimmedName !== '' ? { name: trimmedName } : {}),
        source: 'design',
        preview_id: this.designPreview.id,
        ...(trimmedTranscript !== '' ? { transcript: trimmedTranscript } : {}),
        force: false
      };
    }

    const gen = ++this.#saveGen;
    this.saving = true;
    try {
      const { voice } = await api.addVoice(body);
      if (!this.#alive || gen !== this.#saveGen) return;
      this.voices = [voice, ...this.voices.filter((item) => item.slug !== voice.slug)];
      this.#stopDraftPlayback();
      this.#revokeUploadClip();
      this.uploadError = null;
      this.recorder.clearClip();
      this.designPreview = null;
      this.designError = null;
      this.name = '';
      this.slug = '';
      this.transcript = '';
      this.#slugManual = false;
      this.saveNotice = `Saved "${voice.name}" (${voice.slug}).`;
    } catch (error) {
      if (!this.#alive || gen !== this.#saveGen) return;
      this.saveError = errorWords(error);
    } finally {
      if (gen === this.#saveGen) this.saving = false;
    }
  }

  toggleDraftPlayback(url?: string): void {
    const targetUrl = url ?? this.activeDraftUrl;
    if (!targetUrl) return;
    this.#toggleOrStart(VOICE_DRAFT_ORDINAL, targetUrl, `draft:${targetUrl}`);
  }

  toggleVoicePlayback(slug: string): void {
    const url = voiceAudioUrl(slug);
    this.#toggleOrStart(VOICE_LIBRARY_ORDINAL, url, `voice:${slug}`);
  }

  stopPlayback(): void {
    if (this.#player.ordinal === VOICE_DRAFT_ORDINAL || this.#player.ordinal === VOICE_LIBRARY_ORDINAL) {
      this.#player.stop();
      this.activeAudioKey = null;
    }
  }

  requestDelete(voice: VoiceRecord): void {
    this.deleteTarget = voice;
    this.deleteError = null;
  }

  cancelDelete(): void {
    if (this.deleting) return;
    this.deleteTarget = null;
    this.deleteError = null;
  }

  async confirmDelete(): Promise<void> {
    if (!this.deleteTarget || this.deleting) return;
    const slug = this.deleteTarget.slug;
    const gen = ++this.#deleteGen;
    this.deleting = true;
    this.deleteError = null;
    try {
      await api.deleteVoice(slug);
      if (!this.#alive || gen !== this.#deleteGen) return;
      if (this.#player.ordinal === VOICE_LIBRARY_ORDINAL && this.activeAudioKey === `voice:${slug}`) {
        this.#player.stop();
        this.activeAudioKey = null;
      }
      this.voices = this.voices.filter((item) => item.slug !== slug);
      this.deleteTarget = null;
    } catch (error) {
      if (!this.#alive || gen !== this.#deleteGen) return;
      this.deleteError = errorWords(error);
    } finally {
      if (gen === this.#deleteGen) this.deleting = false;
    }
  }

  tryVoice(slug: string): void {
    setPendingTryVoice(slug);
    void this.#navigate('/try');
  }
}
