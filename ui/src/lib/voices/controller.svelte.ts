// Voices workspace controller (WS79 slice C): manages library list, upload/record/design drafts,
// shared player playback with activeAudioKey gating, delete confirmation, and /try handoff.
import { goto } from '$app/navigation';
import { api, voiceAudioUrl } from '$lib/api/client';
import { ApiError, FIXED_MESSAGE, NetworkError } from '$lib/api/errors';
import type {
  KeyName,
  VoiceCreateRequest,
  VoiceDesignPreviewItem,
  VoiceDesignProvider,
  VoiceDesignRequest,
  VoiceDesignStatus,
  VoiceElevenLabsUnlinkRequest,
  VoiceElevenLabsUploadRequest,
  VoiceRecord,
  VoiceSaveRemoteRequest
} from '$lib/api/types';
import { jobs, setPendingTryVoice } from '$lib/app.svelte';
import { missingKeys } from '$lib/keys.svelte';
import { player, type Player } from '$lib/player.svelte';
import {
  VOICE_SLUG_RE,
  decodeAndEncodeMonoWav16,
  slugifyVoiceName,
  type EncodedVoiceAudio
} from './audio';
import { VoiceRecorder } from './recorder.svelte';
import {
  ELEVENLABS_PROMPT_MAX_CHARS,
  ELEVENLABS_PROMPT_MIN_CHARS,
  ELEVENLABS_TEXT_MAX_CHARS,
  ELEVENLABS_TEXT_MIN_CHARS,
  REQUIRES_VERIFICATION_NOTICE,
  hostedVoiceFailureView,
  voiceElevenLabsState,
  type HostedVoiceFailureView,
  type VoiceDesignBatch,
  type VoiceDesignConfirmSnapshot,
  type VoiceElevenLabsLinkState,
  type VoiceSaveRemoteConfirmSnapshot
} from './hosted';

export {
  ELEVENLABS_PROMPT_MAX_CHARS,
  ELEVENLABS_PROMPT_MIN_CHARS,
  ELEVENLABS_TEXT_MAX_CHARS,
  ELEVENLABS_TEXT_MIN_CHARS,
  REQUIRES_VERIFICATION_NOTICE,
  hostedVoiceFailureView,
  voiceElevenLabsState,
  type HostedVoiceFailureView,
  type VoiceDesignBatch,
  type VoiceDesignConfirmSnapshot,
  type VoiceElevenLabsLinkState,
  type VoiceSaveRemoteConfirmSnapshot
};

export const VOICE_DRAFT_ORDINAL = -1;
export const VOICE_LIBRARY_ORDINAL = -2;

export type VoiceAddMode = 'upload' | 'record' | 'design';
export type VoiceDesignPreview = VoiceDesignPreviewItem;

type PendingHostedAction =
  | { kind: 'design'; snapshot: VoiceDesignConfirmSnapshot }
  | { kind: 'save-remote'; snapshot: VoiceSaveRemoteConfirmSnapshot }
  | { kind: 'upload'; voice: VoiceRecord; removeBackgroundNoise: boolean }
  | { kind: 'unlink-remote'; voice: VoiceRecord }
  | { kind: 'delete-remote'; voice: VoiceRecord };

function collapseWhitespace(value: string): string {
  return value.replace(/\s+/g, ' ').trim();
}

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

  designProvider = $state<VoiceDesignProvider>('local-http');
  designPrompt = $state('');
  designText = $state('');
  designModel = $state('');
  designing = $state(false);
  designBatch = $state.raw<VoiceDesignBatch | null>(null);
  selectedPreviewId = $state<string | null>(null);
  designError = $state<string | null>(null);
  designFailureView = $state.raw<HostedVoiceFailureView | null>(null);

  saveRemote = $state(false);
  checkingKeys = $state(false);
  popupMissing = $state.raw<KeyName[]>([]);
  keysDialogOpen = $state(false);
  designConfirm = $state.raw<VoiceDesignConfirmSnapshot | null>(null);
  saveRemoteConfirm = $state.raw<VoiceSaveRemoteConfirmSnapshot | null>(null);

  saving = $state(false);
  saveError = $state<string | null>(null);
  saveFailureView = $state.raw<HostedVoiceFailureView | null>(null);
  saveNotice = $state<string | null>(null);

  deleteTarget = $state.raw<VoiceRecord | null>(null);
  deleteRemote = $state(false);
  deleting = $state(false);
  deleteError = $state<string | null>(null);
  deleteFailureView = $state.raw<HostedVoiceFailureView | null>(null);

  libraryNotice = $state<string | null>(null);
  verificationNotice = $state<string | null>(null);
  libraryError = $state<string | null>(null);

  uploadElevenLabsTarget = $state.raw<VoiceRecord | null>(null);
  uploadRemoveBackgroundNoise = $state(false);
  uploadingElevenLabs = $state(false);
  uploadElevenLabsError = $state<string | null>(null);
  uploadElevenLabsFailureView = $state.raw<HostedVoiceFailureView | null>(null);

  unlinkElevenLabsTarget = $state.raw<VoiceRecord | null>(null);
  unlinkDeleteRemote = $state(false);
  unlinkingElevenLabs = $state(false);
  unlinkElevenLabsError = $state<string | null>(null);
  unlinkElevenLabsFailureView = $state.raw<HostedVoiceFailureView | null>(null);

  activeAudioKey = $state<string | null>(null);

  #slugManual = false;
  #loadGen = 0;
  #uploadGen = 0;
  #designGen = 0;
  #saveGen = 0;
  #deleteGen = 0;
  #uploadElGen = 0;
  #unlinkElGen = 0;
  #keyCheckGen = 0;
  #pendingHostedAction: PendingHostedAction | null = null;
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

  get designPreview(): VoiceDesignPreview | null {
    if (!this.designBatch) return null;
    if (this.selectedPreviewId !== null) {
      const found = this.designBatch.previews.find((p) => p.id === this.selectedPreviewId);
      if (found) return found;
    }
    return this.designBatch.previews[0] ?? null;
  }

  get activeDraftUrl(): string | null {
    if (this.mode === 'upload') return this.uploadClip?.blobUrl ?? null;
    if (this.mode === 'record') return this.recorder.clip?.blobUrl ?? null;
    return this.designPreview?.audio_url ?? null;
  }

  get designPromptError(): string | null {
    if (this.designProvider !== 'elevenlabs') return null;
    const prompt = collapseWhitespace(this.designPrompt);
    if (prompt === '') return null;
    if (prompt.length < ELEVENLABS_PROMPT_MIN_CHARS || prompt.length > ELEVENLABS_PROMPT_MAX_CHARS) {
      return `Voice description must be ${ELEVENLABS_PROMPT_MIN_CHARS}–${ELEVENLABS_PROMPT_MAX_CHARS} characters for ElevenLabs.`;
    }
    return null;
  }

  get designTextError(): string | null {
    if (this.designProvider !== 'elevenlabs') return null;
    const text = collapseWhitespace(this.designText);
    if (text === '') return null;
    if (text.length < ELEVENLABS_TEXT_MIN_CHARS || text.length > ELEVENLABS_TEXT_MAX_CHARS) {
      return `Preview line must be ${ELEVENLABS_TEXT_MIN_CHARS}–${ELEVENLABS_TEXT_MAX_CHARS} characters for ElevenLabs, or leave blank to auto-generate.`;
    }
    return null;
  }

  get canDesign(): boolean {
    if (this.designing || this.saving || this.checkingKeys || this.#jobsBusy()) return false;
    const prompt = collapseWhitespace(this.designPrompt);
    if (this.designProvider === 'local-http') {
      return this.design?.configured === true && prompt !== '';
    }
    if (prompt.length < ELEVENLABS_PROMPT_MIN_CHARS || prompt.length > ELEVENLABS_PROMPT_MAX_CHARS) {
      return false;
    }
    const text = collapseWhitespace(this.designText);
    if (text !== '' && (text.length < ELEVENLABS_TEXT_MIN_CHARS || text.length > ELEVENLABS_TEXT_MAX_CHARS)) {
      return false;
    }
    return true;
  }

  get canSave(): boolean {
    if (this.saving || this.uploading || this.designing || this.checkingKeys || this.#jobsBusy() || !this.slugValid) {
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
      this.#uploadElGen += 1;
      this.#unlinkElGen += 1;
      this.#keyCheckGen += 1;
      this.loading = false;
      this.uploading = false;
      this.designing = false;
      this.saving = false;
      this.deleting = false;
      this.uploadingElevenLabs = false;
      this.unlinkingElevenLabs = false;
      this.checkingKeys = false;
      this.popupMissing = [];
      this.designConfirm = null;
      this.saveRemoteConfirm = null;
      this.uploadElevenLabsTarget = null;
      this.uploadRemoveBackgroundNoise = false;
      this.unlinkElevenLabsTarget = null;
      this.unlinkDeleteRemote = false;
      this.deleteTarget = null;
      this.deleteRemote = false;
      this.#pendingHostedAction = null;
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
    this.designFailureView = null;
    this.saveError = null;
    this.saveFailureView = null;
    this.saveNotice = null;
    if (!this.canDesign) return;

    const prompt = collapseWhitespace(this.designPrompt);
    const trimmedText = collapseWhitespace(this.designText);
    const trimmedModel = collapseWhitespace(this.designModel);

    if (this.designProvider === 'elevenlabs') {
      const snapshot: VoiceDesignConfirmSnapshot = {
        prompt,
        text: trimmedText !== '' ? trimmedText : null,
        model: trimmedModel !== '' ? trimmedModel : null
      };
      const keyState = await this.#checkElevenLabsKey('design');
      if (keyState === 'error' || keyState === 'stale') return;
      if (keyState === 'missing') {
        this.#pendingHostedAction = { kind: 'design', snapshot };
        this.popupMissing = ['ELEVENLABS_API_KEY'];
        return;
      }
      this.designConfirm = snapshot;
      return;
    }

    this.#stopDraftPlayback();
    const gen = ++this.#designGen;
    this.designing = true;

    const body: VoiceDesignRequest = { prompt };
    if (trimmedText !== '') body.text = trimmedText;
    if (trimmedModel !== '') body.model = trimmedModel;

    try {
      const response = await api.designVoice(body);
      if (!this.#alive || gen !== this.#designGen) return;
      if (response.ok) {
        this.designBatch = {
          provider: response.provider,
          transcript: response.transcript,
          design_prompt: response.design_prompt,
          previews: response.previews
        };
        this.selectedPreviewId = response.previews[0]?.id ?? null;
        this.saveRemote = false;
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

  async #checkElevenLabsKey(
    target: 'design' | 'save' | 'library' | 'unlink' | 'delete'
  ): Promise<'present' | 'missing' | 'error' | 'stale'> {
    const gen = ++this.#keyCheckGen;
    this.checkingKeys = true;
    try {
      const view = await api.keys();
      if (!this.#alive || gen !== this.#keyCheckGen) return 'stale';
      return missingKeys(['ELEVENLABS_API_KEY'], view).length === 0 ? 'present' : 'missing';
    } catch (error) {
      if (!this.#alive || gen !== this.#keyCheckGen) return 'stale';
      const msg = errorWords(error);
      if (target === 'design') this.designError = msg;
      else if (target === 'save') this.saveError = msg;
      else if (target === 'library') this.libraryError = msg;
      else if (target === 'unlink') this.unlinkElevenLabsError = msg;
      else this.deleteError = msg;
      return 'error';
    } finally {
      if (gen === this.#keyCheckGen) this.checkingKeys = false;
    }
  }

  clearDesignPreview(): void {
    this.#designGen += 1;
    this.designing = false;
    this.#stopDraftPlayback();
    this.designBatch = null;
    this.selectedPreviewId = null;
    this.saveRemote = false;
    this.designError = null;
    this.designFailureView = null;
  }

  async saveVoice(): Promise<void> {
    this.saveError = null;
    this.saveFailureView = null;
    this.saveNotice = null;
    if (!this.canSave) return;

    const slug = this.slug.trim();
    const trimmedName = this.name.trim();
    const trimmedTranscript = this.transcript.trim();

    if (this.mode === 'design' && this.saveRemote && this.designBatch?.provider === 'elevenlabs') {
      const preview = this.designPreview;
      if (!preview) return;
      const snapshot: VoiceSaveRemoteConfirmSnapshot = {
        preview_id: preview.id,
        slug,
        ...(trimmedName !== '' ? { name: trimmedName } : {})
      };
      const keyState = await this.#checkElevenLabsKey('save');
      if (keyState === 'error' || keyState === 'stale') return;
      if (keyState === 'missing') {
        this.#pendingHostedAction = { kind: 'save-remote', snapshot };
        this.popupMissing = ['ELEVENLABS_API_KEY'];
        return;
      }
      this.saveRemoteConfirm = snapshot;
      return;
    }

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
      const preview = this.designPreview;
      if (!preview) return;
      body = {
        slug,
        ...(trimmedName !== '' ? { name: trimmedName } : {}),
        source: 'design',
        preview_id: preview.id,
        ...(trimmedTranscript !== '' ? { transcript: trimmedTranscript } : {}),
        force: false
      };
    }

    const gen = ++this.#saveGen;
    this.saving = true;
    try {
      const { voice } = await api.addVoice(body);
      if (!this.#alive || gen !== this.#saveGen) return;
      this.#finishSavedVoice(voice, `Saved "${voice.name}" (${voice.slug}).`);
    } catch (error) {
      if (!this.#alive || gen !== this.#saveGen) return;
      this.saveError = errorWords(error);
    } finally {
      if (gen === this.#saveGen) this.saving = false;
    }
  }

  #finishSavedVoice(voice: VoiceRecord, notice: string): void {
    this.voices = [voice, ...this.voices.filter((item) => item.slug !== voice.slug)];
    this.#stopDraftPlayback();
    this.#revokeUploadClip();
    this.uploadError = null;
    this.recorder.clearClip();
    this.designBatch = null;
    this.selectedPreviewId = null;
    this.saveRemote = false;
    this.designError = null;
    this.designFailureView = null;
    this.name = '';
    this.slug = '';
    this.transcript = '';
    this.#slugManual = false;
    this.saveNotice = notice;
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
    this.deleteRemote = false;
    this.deleteError = null;
    this.deleteFailureView = null;
  }

  setDeleteRemote(next: boolean): void {
    this.deleteRemote = next && this.deleteTarget?.elevenlabs !== null;
    this.deleteError = null;
    this.deleteFailureView = null;
  }

  cancelDelete(): void {
    if (this.deleting) return;
    this.deleteTarget = null;
    this.deleteRemote = false;
    this.deleteError = null;
    this.deleteFailureView = null;
  }

  #finishDeletedVoice(slug: string): void {
    if (this.#player.ordinal === VOICE_LIBRARY_ORDINAL && this.activeAudioKey === `voice:${slug}`) {
      this.#player.stop();
      this.activeAudioKey = null;
    }
    this.voices = this.voices.filter((item) => item.slug !== slug);
    this.deleteTarget = null;
    this.deleteRemote = false;
    this.deleteError = null;
    this.deleteFailureView = null;
  }

  async confirmDelete(): Promise<void> {
    if (!this.deleteTarget || this.deleting || this.checkingKeys) return;
    const voice = this.deleteTarget;
    const slug = voice.slug;
    const remoteVoiceId = this.deleteRemote ? (voice.elevenlabs?.voice_id ?? null) : null;
    this.deleteError = null;
    this.deleteFailureView = null;

    if (remoteVoiceId !== null) {
      if (this.#jobsBusy()) return;
      const keyState = await this.#checkElevenLabsKey('delete');
      if (keyState === 'error' || keyState === 'stale') return;
      if (keyState === 'missing') {
        this.deleteTarget = null;
        this.#pendingHostedAction = { kind: 'delete-remote', voice };
        this.popupMissing = ['ELEVENLABS_API_KEY'];
        return;
      }
    }

    const gen = ++this.#deleteGen;
    this.deleting = true;
    try {
      if (remoteVoiceId !== null) {
        const response = await api.deleteVoiceRemote(slug, {
          delete_remote: true,
          confirm: { slug, voice_id: remoteVoiceId }
        });
        if (!this.#alive || gen !== this.#deleteGen) return;
        if (response.ok) {
          this.#finishDeletedVoice(slug);
          this.verificationNotice = null;
          this.libraryNotice = `Deleted "${voice.name}" locally and from ElevenLabs.`;
        } else if (response.failure.kind === 'missing_key') {
          this.deleteTarget = null;
          this.#pendingHostedAction = { kind: 'delete-remote', voice };
          this.popupMissing = ['ELEVENLABS_API_KEY'];
        } else {
          this.deleteFailureView = hostedVoiceFailureView(response.failure);
        }
      } else {
        await api.deleteVoice(slug);
        if (!this.#alive || gen !== this.#deleteGen) return;
        this.#finishDeletedVoice(slug);
      }
    } catch (error) {
      if (!this.#alive || gen !== this.#deleteGen) return;
      this.deleteError = errorWords(error);
    } finally {
      if (gen === this.#deleteGen) this.deleting = false;
    }
  }

  setDesignProvider(next: VoiceDesignProvider): void {
    if (next === this.designProvider) return;
    this.#stopDraftPlayback();
    this.designProvider = next;
    this.saveRemote = false;
    this.designError = null;
    this.designFailureView = null;
    this.saveError = null;
    this.saveFailureView = null;
    this.saveNotice = null;
  }

  selectPreview(id: string): void {
    if (!this.designBatch?.previews.some((p) => p.id === id)) return;
    this.selectedPreviewId = id;
    this.saveError = null;
    this.saveFailureView = null;
  }

  isPreviewPlaying(url: string): boolean {
    return (
      this.#player.ordinal === VOICE_DRAFT_ORDINAL &&
      this.activeAudioKey === `draft:${url}` &&
      this.#player.playing
    );
  }

  setSaveRemote(next: boolean): void {
    this.saveRemote = next && this.designBatch?.provider === 'elevenlabs';
    this.saveError = null;
    this.saveFailureView = null;
    this.saveNotice = null;
  }

  /** MissingKeyPopup.onsaved: transitions directly to opening the confirmation dialog; NEVER auto-posts. */
  afterKeyPopup(): void {
    this.popupMissing = [];
    const pending = this.#pendingHostedAction;
    this.#pendingHostedAction = null;
    if (!pending) return;
    if (pending.kind === 'design') {
      this.designConfirm = pending.snapshot;
    } else if (pending.kind === 'save-remote') {
      this.saveRemoteConfirm = pending.snapshot;
    } else if (pending.kind === 'upload') {
      this.uploadRemoveBackgroundNoise = pending.removeBackgroundNoise;
      this.uploadElevenLabsTarget = pending.voice;
    } else if (pending.kind === 'unlink-remote') {
      this.unlinkDeleteRemote = true;
      this.unlinkElevenLabsTarget = pending.voice;
    } else {
      this.deleteRemote = true;
      this.deleteTarget = pending.voice;
    }
  }

  dismissKeyPopup(): void {
    this.popupMissing = [];
    this.#pendingHostedAction = null;
  }

  dismissDesignConfirm(): void {
    this.designConfirm = null;
  }

  async confirmDesign(): Promise<void> {
    if (!this.designConfirm || this.designing || this.#jobsBusy()) return;
    const snap = this.designConfirm;
    this.designConfirm = null;
    this.designError = null;
    this.designFailureView = null;
    this.saveError = null;
    this.saveFailureView = null;
    this.saveNotice = null;

    this.#stopDraftPlayback();
    const gen = ++this.#designGen;
    this.designing = true;

    const body: VoiceDesignRequest = {
      provider: 'elevenlabs',
      prompt: snap.prompt,
      ...(snap.text !== null ? { text: snap.text } : {}),
      ...(snap.model !== null ? { model: snap.model } : {}),
      confirm: {
        provider: 'elevenlabs',
        prompt: snap.prompt,
        text: snap.text,
        model: snap.model
      }
    };

    try {
      const response = await api.designVoice(body);
      if (!this.#alive || gen !== this.#designGen) return;
      if (response.ok) {
        this.designBatch = {
          provider: response.provider,
          transcript: response.transcript,
          design_prompt: response.design_prompt,
          previews: response.previews
        };
        this.selectedPreviewId = response.previews[0]?.id ?? null;
        this.saveRemote = false;
      } else if (response.failure.kind === 'missing_key') {
        this.#pendingHostedAction = { kind: 'design', snapshot: snap };
        this.popupMissing = ['ELEVENLABS_API_KEY'];
      } else if (response.failure.kind) {
        this.designFailureView = hostedVoiceFailureView({
          kind: response.failure.kind,
          message: response.failure.message,
          status: response.failure.status ?? null
        });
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

  dismissSaveRemoteConfirm(): void {
    this.saveRemoteConfirm = null;
  }

  async confirmSaveRemote(): Promise<void> {
    if (!this.saveRemoteConfirm || this.saving || this.#jobsBusy()) return;
    const snap = this.saveRemoteConfirm;
    this.saveRemoteConfirm = null;
    this.saveError = null;
    this.saveFailureView = null;
    this.saveNotice = null;

    const body: VoiceSaveRemoteRequest = {
      preview_id: snap.preview_id,
      slug: snap.slug,
      ...(snap.name !== undefined ? { name: snap.name } : {}),
      force: false,
      confirm: {
        preview_id: snap.preview_id,
        slug: snap.slug,
        save_remote: true
      }
    };

    const gen = ++this.#saveGen;
    this.saving = true;
    try {
      const response = await api.saveRemoteDesign(body);
      if (!this.#alive || gen !== this.#saveGen) return;
      if (response.ok) {
        this.#finishSavedVoice(
          response.voice,
          `Saved "${response.voice.name}" (${response.voice.slug}) and linked to ElevenLabs.`
        );
      } else if (response.failure.kind === 'missing_key') {
        this.#pendingHostedAction = { kind: 'save-remote', snapshot: snap };
        this.popupMissing = ['ELEVENLABS_API_KEY'];
      } else {
        this.saveFailureView = hostedVoiceFailureView(response.failure);
      }
    } catch (error) {
      if (!this.#alive || gen !== this.#saveGen) return;
      this.saveError = errorWords(error);
    } finally {
      if (gen === this.#saveGen) this.saving = false;
    }
  }

  openKeysDialog(): void {
    this.keysDialogOpen = true;
  }

  async requestUploadElevenLabs(voice: VoiceRecord): Promise<void> {
    if (voice.elevenlabs !== null || this.uploadingElevenLabs || this.checkingKeys || this.#jobsBusy()) return;
    this.libraryError = null;
    this.libraryNotice = null;
    this.verificationNotice = null;
    this.uploadElevenLabsError = null;
    this.uploadElevenLabsFailureView = null;

    const keyState = await this.#checkElevenLabsKey('library');
    if (keyState === 'error' || keyState === 'stale') return;
    if (keyState === 'missing') {
      this.#pendingHostedAction = { kind: 'upload', voice, removeBackgroundNoise: false };
      this.popupMissing = ['ELEVENLABS_API_KEY'];
      return;
    }
    this.uploadRemoveBackgroundNoise = false;
    this.uploadElevenLabsTarget = voice;
  }

  setUploadRemoveBackgroundNoise(next: boolean): void {
    this.uploadRemoveBackgroundNoise = next;
  }

  cancelUploadElevenLabs(): void {
    if (this.uploadingElevenLabs) return;
    this.uploadElevenLabsTarget = null;
    this.uploadRemoveBackgroundNoise = false;
    this.uploadElevenLabsError = null;
    this.uploadElevenLabsFailureView = null;
  }

  async confirmUploadElevenLabs(): Promise<void> {
    if (!this.uploadElevenLabsTarget || this.uploadingElevenLabs || this.#jobsBusy()) return;
    const voice = this.uploadElevenLabsTarget;
    const removeBg = this.uploadRemoveBackgroundNoise;
    this.uploadElevenLabsError = null;
    this.uploadElevenLabsFailureView = null;
    this.libraryError = null;
    this.libraryNotice = null;
    this.verificationNotice = null;

    const body: VoiceElevenLabsUploadRequest = {
      name: voice.name,
      remove_background_noise: removeBg,
      confirm: {
        slug: voice.slug,
        sha256: voice.sha256
      }
    };

    const gen = ++this.#uploadElGen;
    this.uploadingElevenLabs = true;
    try {
      const response = await api.uploadVoiceElevenLabs(voice.slug, body);
      if (!this.#alive || gen !== this.#uploadElGen) return;
      if (response.ok) {
        this.voices = this.voices.map((item) => (item.slug === response.voice.slug ? response.voice : item));
        this.uploadElevenLabsTarget = null;
        this.uploadRemoveBackgroundNoise = false;
        this.libraryNotice = `Uploaded "${response.voice.name}" (${response.voice.slug}) to ElevenLabs.`;
        if (response.requires_verification) {
          this.verificationNotice = REQUIRES_VERIFICATION_NOTICE;
        }
      } else if (response.failure.kind === 'missing_key') {
        this.uploadElevenLabsTarget = null;
        this.#pendingHostedAction = { kind: 'upload', voice, removeBackgroundNoise: removeBg };
        this.popupMissing = ['ELEVENLABS_API_KEY'];
      } else {
        this.uploadElevenLabsFailureView = hostedVoiceFailureView(response.failure);
      }
    } catch (error) {
      if (!this.#alive || gen !== this.#uploadElGen) return;
      this.uploadElevenLabsError = errorWords(error);
    } finally {
      if (gen === this.#uploadElGen) this.uploadingElevenLabs = false;
    }
  }

  requestUnlinkElevenLabs(voice: VoiceRecord): void {
    if (voice.elevenlabs === null) return;
    this.unlinkElevenLabsTarget = voice;
    this.unlinkDeleteRemote = false;
    this.unlinkElevenLabsError = null;
    this.unlinkElevenLabsFailureView = null;
    this.libraryError = null;
    this.libraryNotice = null;
    this.verificationNotice = null;
  }

  setUnlinkDeleteRemote(next: boolean): void {
    this.unlinkDeleteRemote = next;
    this.unlinkElevenLabsError = null;
    this.unlinkElevenLabsFailureView = null;
  }

  cancelUnlinkElevenLabs(): void {
    if (this.unlinkingElevenLabs) return;
    this.unlinkElevenLabsTarget = null;
    this.unlinkDeleteRemote = false;
    this.unlinkElevenLabsError = null;
    this.unlinkElevenLabsFailureView = null;
  }

  async confirmUnlinkElevenLabs(): Promise<void> {
    const voice = this.unlinkElevenLabsTarget;
    if (
      !voice ||
      !voice.elevenlabs ||
      this.unlinkingElevenLabs ||
      this.checkingKeys ||
      this.#jobsBusy()
    ) {
      return;
    }
    const voiceId = voice.elevenlabs.voice_id;
    const deleteRemote = this.unlinkDeleteRemote;
    this.unlinkElevenLabsError = null;
    this.unlinkElevenLabsFailureView = null;
    this.libraryError = null;
    this.libraryNotice = null;
    this.verificationNotice = null;

    if (deleteRemote) {
      const keyState = await this.#checkElevenLabsKey('unlink');
      if (keyState === 'error' || keyState === 'stale') return;
      if (keyState === 'missing') {
        this.unlinkElevenLabsTarget = null;
        this.#pendingHostedAction = { kind: 'unlink-remote', voice };
        this.popupMissing = ['ELEVENLABS_API_KEY'];
        return;
      }
    }

    const body: VoiceElevenLabsUnlinkRequest = deleteRemote
      ? { delete_remote: true, confirm: { slug: voice.slug, voice_id: voiceId } }
      : { delete_remote: false };

    const gen = ++this.#unlinkElGen;
    this.unlinkingElevenLabs = true;
    try {
      const response = await api.unlinkVoiceElevenLabs(voice.slug, body);
      if (!this.#alive || gen !== this.#unlinkElGen) return;
      if (response.ok) {
        this.voices = this.voices.map((item) => (item.slug === response.voice.slug ? response.voice : item));
        this.unlinkElevenLabsTarget = null;
        this.unlinkDeleteRemote = false;
        this.libraryNotice = deleteRemote
          ? `Unlinked "${response.voice.name}" and deleted it from ElevenLabs.`
          : `Unlinked "${response.voice.name}" from ElevenLabs.`;
      } else if (response.failure.kind === 'missing_key') {
        this.unlinkElevenLabsTarget = null;
        this.#pendingHostedAction = { kind: 'unlink-remote', voice };
        this.popupMissing = ['ELEVENLABS_API_KEY'];
      } else {
        this.unlinkElevenLabsFailureView = hostedVoiceFailureView(response.failure);
      }
    } catch (error) {
      if (!this.#alive || gen !== this.#unlinkElGen) return;
      this.unlinkElevenLabsError = errorWords(error);
    } finally {
      if (gen === this.#unlinkElGen) this.unlinkingElevenLabs = false;
    }
  }

  tryVoice(slug: string): void {
    setPendingTryVoice(slug);
    void this.#navigate('/try');
  }
}
