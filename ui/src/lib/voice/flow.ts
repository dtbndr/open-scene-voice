// The voice start flow as explicit phases, mirroring the beats flow. `transition` is pure: a paid request is posted only
// from the confirmation's own confirm; the popup callback, "Try again", a rejected snapshot and a resumed run never reach
// `starting`, they go back to a fresh read and a fresh confirmation.
import { snapshotFor } from '../api/confirm';
import { tryAgainMode } from './failure';
import type { SceneStatus } from '../jobs/reduce';
import { KEY_NAMES, type Catalog, type CatalogCustomVoice, type CloningMode, type FailureKind, type JobMode, type KeyName, type ProjectDetail } from '../api/types';

export interface VoiceFailure {
  kind: FailureKind;
  status: number | null;
  message: string;
  /** The scene the last `fail` event names (the server always sends it; align uses it for "Scene N: "). */
  scene?: number | null;
}

export type VoicePhase =
  | { phase: 'choose' }
  | { phase: 'popup' }
  | { phase: 'confirming' }
  | { phase: 'starting' }
  | { phase: 'running' }
  | { phase: 'failed'; failure: VoiceFailure }
  | { phase: 'cancelled' }
  | { phase: 'showing' };

export type VoiceAction =
  | { type: 'press'; keysMissing: boolean }
  | { type: 'popupDone' }
  | { type: 'popupCancel' }
  | { type: 'dismiss' }
  | { type: 'resumed' }
  | { type: 'confirm' }
  | { type: 'rejected'; reason: 'changed' | 'not_allowed' | 'busy' }
  | { type: 'started' }
  | { type: 'ended'; outcome: 'done' | 'cancelled' | 'failed'; failure?: VoiceFailure }
  | { type: 'tryAgain' }
  | { type: 'back' }
  | { type: 'redo' };

const CHOOSE: VoicePhase = { phase: 'choose' };
const CONFIRMING: VoicePhase = { phase: 'confirming' };
const OTHER: VoiceFailure = { kind: 'other', status: null, message: '' };

/** State and action in, state out. An action that does not apply leaves the state unchanged. */
export function transition(state: VoicePhase, action: VoiceAction): VoicePhase {
  switch (action.type) {
    case 'press':
      if (state.phase !== 'choose') return state;
      return action.keysMissing ? { phase: 'popup' } : CONFIRMING;
    case 'popupDone':
      return state.phase === 'popup' ? CONFIRMING : state;
    case 'popupCancel':
      return state.phase === 'popup' ? CHOOSE : state;
    case 'dismiss':
      return state.phase === 'confirming' ? CHOOSE : state;
    case 'resumed':
      return state.phase === 'choose' ? { phase: 'running' } : state;
    case 'confirm':
      return state.phase === 'confirming' ? { phase: 'starting' } : state;
    case 'rejected':
      return state.phase === 'starting' ? CHOOSE : state;
    case 'started':
      return state.phase === 'starting' ? { phase: 'running' } : state;
    case 'ended': {
      if (state.phase !== 'running') return state;
      if (action.outcome === 'done') return { phase: 'showing' };
      if (action.outcome === 'cancelled') return { phase: 'cancelled' };
      const failure = action.failure ?? OTHER;
      return failure.kind === 'missing_key' ? { phase: 'popup' } : { phase: 'failed', failure };
    }
    case 'tryAgain':
      return state.phase === 'failed' ? CONFIRMING : state;
    case 'back':
      return state.phase === 'failed' || state.phase === 'cancelled' ? CHOOSE : state;
    case 'redo':
      return state.phase === 'showing' ? CHOOSE : state;
  }
}

// ---- Choice screen (slice D) ----------------------------------------------------------------------------------------

export type VoiceMode = JobMode;
/** Where the voice page opens: nothing voiced yet, some scenes voiced, or every scene voiced. */
export type VoiceEntry = 'fresh' | 'partly' | 'full';

// Approved wording (owner, 2026-11-21): every new string of the choice screen lives here. The radio labels are the approved long forms.
export const MODEL_LABELS: Record<string, string> = {
  'google/gemini-3.8-flash-tts': 'Gemini 3.8 Flash (OpenRouter key)',
  'google/gemini-3.8-flash-lite-tts': 'Gemini 3.8 Flash-Lite (OpenRouter key)',
  'fish-audio/s3-pro': 'Fish Audio S3 Pro — Clone (OpenRouter key)',
  'deepgram-aura-2': 'Deepgram Aura-2 (Deepgram key)',
  'deepgram-flux': 'Deepgram Flux (Deepgram key)',
  eleven_flash_v2_5: 'ElevenLabs, quick (ElevenLabs key)',
  eleven_v4: 'ElevenLabs, highest quality (ElevenLabs key)',
  'local-kokoro': 'Local — Kokoro',
  'local-kitten': 'Local — Kitten',
  'local-piper': 'Local — Piper',
  'local-pocket': 'Local — Pocket (Clone)',
  'local-custom': 'Local — Custom',
  'local-http': 'Local HTTP server (on this computer)'
};
export const VOICE_WORDS = {
  title: 'Voice',
  provider: 'Provider / model',
  voice: 'Voice',
  voiceId: 'Voice ID',
  voiceIdHint: 'Paste the voice ID from your ElevenLabs account.',
  localHttpVoiceHint: 'Pre-built voice name served by your local server.',
  openRouterModelId: 'Model ID',
  openRouterModelIdPlaceholder: 'e.g. openai/gpt-audio-mini',
  openRouterModelIdHint: 'OpenRouter author/model slug (for example, openai/gpt-audio-mini).',
  openRouterVoiceHint: 'Voice name supported by the OpenRouter model.',
  otherOpenRouterModel: 'Other OpenRouter model',
  deepgramAura2VoicePlaceholder: 'e.g. aura-2-thalia-en',
  deepgramAura2VoiceHint: 'Deepgram Aura-2 voice slug starting with aura-2- (for example, aura-2-thalia-en).',
  deepgramFluxVoicePlaceholder: 'e.g. flux-haley-en',
  deepgramFluxVoiceHint: 'Deepgram Flux voice slug starting with flux- (for example, flux-haley-en).',
  style: 'Delivery style',
  stylePlaceholder: 'e.g. "warm, unhurried" (optional)',
  localHttpCloneStyleHint: 'Optional. Not all local cloning models support delivery style.',
  next: 'Next: Generate',
  busy: 'SceneVoice is busy with another job. This button works again when it finishes.',
  busyForeign: 'SceneVoice is busy with another job. Voicing is available again when it finishes.', // approved: the foreign-job view
  unavailable: 'Voicing is not available for this project right now.',
  modeRest: 'Voice the rest',
  modeRestart: 'Start again',
  restNote: 'The rest uses the settings of the scenes already voiced.',
  fullyVoiced: 'Every scene is voiced.',
  toReview: 'Review the scenes',
  startAgain: 'Start again',
  groupLocal: 'On this computer (free)', // owner-given (WS57 ruling 3): heading over the local models
  groupKey: 'Needs a key', // owner-given (WS57 ruling 3): heading over the hosted models
  doneModel: 'Model', // PROPOSED (owner gate, WS57): summary-card label for the model the scenes were voiced with
  doneScenes: 'Scenes voiced',
  checkingLocal: 'Checking local tools on this computer…',
  openLocalTools: 'Open Local tools',
  voiceSource: 'Voice source',
  serverVoice: 'Server voice',
  presetVoice: 'Preset voice',
  clonedVoice: 'Cloned voice',
  manageVoices: 'Manage voices',
  noCustomVoices: 'No cloned voices saved yet. Add one in Voices to use this model.',
  openVoices: 'Open Voices',
  elevenLabsVoiceNotLinked: 'This voice is not linked to ElevenLabs yet. Upload it in Voices to use it here.',
  elevenLabsVoiceOutOfSync: 'This voice is out of sync with ElevenLabs. Unlink and re-upload it in Voices to use it here.',
  reservedCustomPrefix: 'Names starting with custom: are reserved for cloned voices. Switch to Cloned voice instead.'
} as const;

// Approved wording (owner, 2026-11-21): the confirmation (spec text, short model names) and the running view.
export const SHORT_LABELS: Record<string, string> = {
  'google/gemini-3.8-flash-tts': 'Gemini 3.8 Flash',
  'google/gemini-3.8-flash-lite-tts': 'Gemini 3.8 Flash-Lite',
  'fish-audio/s3-pro': 'Fish Audio S3 Pro',
  'deepgram-aura-2': 'Deepgram Aura-2',
  'deepgram-flux': 'Deepgram Flux',
  eleven_flash_v2_5: 'ElevenLabs quick',
  eleven_v4: 'ElevenLabs highest quality',
  'local-kokoro': 'Local — Kokoro',
  'local-kitten': 'Local — Kitten',
  'local-piper': 'Local — Piper',
  'local-pocket': 'Local — Pocket (Clone)',
  'local-custom': 'Local — Custom',
  'local-http': 'Local HTTP server'
};
const LOCAL_HTTP_NOT_READY =
  'Local HTTP server is not ready on this computer yet. Open Local tools to set its URL or check that it is running.';

/** Model display label, preferring dynamic `spec.model_labels[modelId]` when `catalog` is available. */
export function modelLabel(catalog: Catalog | null | undefined, modelId: string, short = false): string {
  const dynamic = catalog ? providerOf(catalog, modelId)?.model_labels?.[modelId] : undefined;
  if (dynamic) return dynamic;
  return (short ? SHORT_LABELS[modelId] : MODEL_LABELS[modelId]) ?? modelId;
}

/** the per-model not-ready sentence; points to Local tools. */
export function localNotReadyText(model: string, catalog?: Catalog | null): string {
  if (model === 'local-http') return LOCAL_HTTP_NOT_READY;
  const label = modelLabel(catalog, model, true);
  return `${label} is not ready on this computer yet.`;
}
export const CONFIRM_WORDS = {
  title: 'Ready to voice this script?',
  quota: 'This uses your provider quota. You can cancel while it runs, but scenes already voiced have already used quota.',
  free: 'Free. Runs on this machine.', // PROPOSED (owner gate): replaces the quota notes for a keyless, local provider
  localHttp: 'Sends text to your configured local server. No API keys are used.',
  back: 'Back'
} as const;

export function confirmNote(local: boolean, modelId?: string | null): string {
  if (modelId === 'local-http') return CONFIRM_WORDS.localHttp;
  return local ? CONFIRM_WORDS.free : CONFIRM_WORDS.quota;
}

const DEEPGRAM_VOICE_PATTERNS: Record<string, RegExp> = {
  'deepgram-aura-2': /^aura-2-[A-Za-z0-9][A-Za-z0-9._-]*$/,
  'deepgram-flux': /^flux-[A-Za-z0-9][A-Za-z0-9._-]*$/
};

export function freeFormVoiceField(specId: string, modelId?: string): { label: string; hint: string; placeholder?: string } {
  if (specId === 'elevenlabs') return { label: VOICE_WORDS.voiceId, hint: VOICE_WORDS.voiceIdHint };
  if (specId === 'local_http') return { label: VOICE_WORDS.voice, hint: VOICE_WORDS.localHttpVoiceHint };
  if (specId === 'openrouter') return { label: VOICE_WORDS.voice, hint: VOICE_WORDS.openRouterVoiceHint };
  if (specId === 'deepgram') {
    if (modelId === 'deepgram-flux') {
      return {
        label: VOICE_WORDS.voice,
        hint: VOICE_WORDS.deepgramFluxVoiceHint,
        placeholder: VOICE_WORDS.deepgramFluxVoicePlaceholder
      };
    }
    return {
      label: VOICE_WORDS.voice,
      hint: VOICE_WORDS.deepgramAura2VoiceHint,
      placeholder: VOICE_WORDS.deepgramAura2VoicePlaceholder
    };
  }
  return { label: VOICE_WORDS.voice, hint: '' };
}

/** Storage key for per-provider (or per-model for Deepgram) free-form voices so Aura-2 and Flux stay isolated. */
export function freeFormKey(specId: string, modelId: string): string {
  return specId === 'deepgram' ? modelId : specId;
}

/** Valid Deepgram voice slug check matching the backend's family-prefix regexes. */
export function isValidDeepgramVoice(modelId: string, voice: string): boolean {
  const pattern = DEEPGRAM_VOICE_PATTERNS[modelId];
  return pattern !== undefined && pattern.test(voice);
}
export const PROGRESS_WORDS = {
  starting: 'Starting...',
  title: 'Generating',
  cancel: 'Cancel',
  stopping: 'Stopping...',
  keepOpen: 'Keep the terminal window open. This can take a few minutes.',
  cancelNote: 'Scenes already voiced have already used quota.',
  done: 'done',
  voicing: 'voicing...',
  waiting: 'waiting',
  play: 'Play scene', // approved: the row play button, for a voiced scene
  pause: 'Pause scene', // the same button while its scene plays
  failed: 'Voicing did not finish.'
} as const;

export function confirmSummary(scenes: number, characters: number, modelId: string | null, catalog?: Catalog | null): string {
  const noun = scenes === 1 ? 'scene' : 'scenes';
  const label = modelId ? modelLabel(catalog, modelId, true) : '';
  return `${scenes} ${noun}, ${characters.toLocaleString('en-GB')} characters, ${label}.`;
}

export function voiceButton(scenes: number): string {
  return `Voice ${scenes} ${scenes === 1 ? 'scene' : 'scenes'}`;
}

/** The scene numbers a synth job covers, from the detail read when it started (the unvoiced ones for the rest). */
export function pendingOrdinals(detail: ProjectDetail, mode: VoiceMode | null): number[] {
  const voiced = new Set((detail.audio?.scenes ?? []).filter((entry) => entry.voiced).map((entry) => entry.ordinal));
  return detail.script.scenes.map((entry) => entry.ordinal).filter((ordinal) => mode !== 'rest' || !voiced.has(ordinal));
}

export type RowStatus = 'done' | 'voicing' | 'waiting';

/** One row per scene number (the pending ones and any the stream reported), in order, keyed by that number. */
export function progressRows(pending: readonly number[], seen: Readonly<Record<number, SceneStatus>>): { ordinal: number; status: RowStatus }[] {
  const ordinals = [...new Set([...pending, ...Object.keys(seen).map(Number)])].sort((a, b) => a - b);
  return ordinals.map((ordinal) => {
    const status = seen[ordinal];
    return { ordinal, status: status === 'done' || status === 'kept' ? 'done' : status === 'started' ? 'voicing' : 'waiting' };
  });
}

/** The cost line shared by the choice screen and the confirmation: "This job: N scenes, M characters. ..." */
export function costLine(scenes: number, characters: number, local = false, modelId?: string): string {
  const noun = scenes === 1 ? 'scene' : 'scenes';
  const tail = modelId === 'local-http' ? CONFIRM_WORDS.localHttp : local ? CONFIRM_WORDS.free : 'Voicing uses your provider quota.';
  return `This job: ${scenes} ${noun}, ${characters.toLocaleString('en-GB')} characters. ${tail}`;
}

/** A local provider runs on this computer: the catalog gives it an `installed` flag, never null. */
export function isLocal(spec: Catalog['providers'][string] | null): boolean {
  return spec !== null && spec.installed !== null && spec.installed !== undefined;
}

/** True while the server's background smoke check for this provider is still running. */
export function isChecking(spec: Catalog['providers'][string] | null): boolean {
  return spec?.checking === true;
}

/** This local model is not ready on this computer yet (and not currently checking). */
export function localNotReady(spec: Catalog['providers'][string] | null, model: string): boolean {
  return isLocal(spec) && !isChecking(spec) && spec?.installed?.[model] === false;
}

/** The delivery style a synth job sends: only when the provider's capabilities accept it. */
export function textFields(
  spec: Catalog['providers'][string] | null,
  style: string
): { instruction?: string } {
  return {
    instruction: spec?.accepts_instruction === true ? style.trim() : undefined
  };
}

/** The voice a provider's list starts on: prefers Leda when present, else the first listed. */
export function defaultVoice(voices: readonly string[]): string {
  return ['Leda'].find((name) => voices.includes(name)) ?? voices[0] ?? '';
}

/** Selectable voices for a provider + model: per-model list when `voices_by_model` exists, else provider-wide `voices` (null means free-form input). */
export function voicesForModel(spec: Catalog['providers'][string] | null, modelId: string): string[] | null {
  if (spec === null) return null;
  if (spec.voices_by_model !== undefined) {
    return spec.voices_by_model[modelId] ?? spec.voices;
  }
  return spec.voices;
}

/** Default voice for a provider + model: prefers `default_voices_by_model[modelId]` when present in the model's voices, else `defaultVoice(voices)`. */
export function defaultVoiceForModel(spec: Catalog['providers'][string] | null, modelId: string): string {
  const voices = voicesForModel(spec, modelId) ?? [];
  const preferred = spec?.default_voices_by_model?.[modelId];
  if (preferred && voices.includes(preferred)) return preferred;
  return defaultVoice(voices);
}

/** Voice cloning capability for a provider + model from the catalog (`'only'`, `'both'`, or `'none'`), mirroring provider_registry.py. */
export function cloningModeFor(spec: Catalog['providers'][string] | null, modelId: string): CloningMode | 'none' {
  if (spec === null) return 'none';
  const byModel = spec.cloning_by_model?.[modelId];
  if (byModel !== undefined) return byModel;
  if (spec.models.includes(modelId)) return 'none';
  if (spec.accepts_custom_model === true && (modelId === OPENROUTER_CUSTOM_SENTINEL || isOpenRouterModelId(modelId))) {
    return spec.custom_model_cloning ?? 'none';
  }
  return 'none';
}

/** True when a saved custom voice has a fresh (non-stale) ElevenLabs link. */
export function isElevenLabsVoiceReady(voice: CatalogCustomVoice): boolean {
  return voice.elevenlabs != null && !voice.elevenlabs.stale;
}

/** Contextual first-tab label for dual-mode providers (`Server voice`, `Voice ID`, or `Preset voice`). */
export function presetTabLabel(specId: string): string {
  if (specId === 'local_http') return VOICE_WORDS.serverVoice;
  if (specId === 'elevenlabs') return VOICE_WORDS.voiceId;
  return VOICE_WORDS.presetVoice;
}

/** Dropdown option label for a saved custom voice, annotating ElevenLabs link status when relevant. */
export function customVoiceOptionLabel(voice: CatalogCustomVoice, specId: string | null): string {
  const base = `${voice.name} (custom:${voice.slug})`;
  if (specId !== 'elevenlabs') return base;
  if (voice.elevenlabs == null) return `${base} (not linked to ElevenLabs)`;
  if (voice.elevenlabs.stale) return `${base} (out of sync with ElevenLabs)`;
  return base;
}

/** Saved Voice Library entries reported by `/api/catalog`. */
export function customVoicesOf(catalog: Catalog | null | undefined): CatalogCustomVoice[] {
  return catalog?.custom_voices ?? [];
}

export function entryOf(detail: ProjectDetail): VoiceEntry {
  const voiced = (detail.audio?.scenes ?? []).filter((entry) => entry.voiced).length;
  const planned = detail.script.scenes.length;
  if (voiced === 0) return 'fresh';
  return voiced >= planned ? 'full' : 'partly';
}

/** The synth mode a press starts, or null when the server's `can` does not allow it. */
export function chooseKind(can: ProjectDetail['can'], mode: VoiceMode): { kind: 'synth'; mode: VoiceMode } | null {
  return can?.synth?.[mode] === true ? { kind: 'synth', mode } : null;
}

/** The mode a page opens on: a fresh project voices all; a partly voiced one offers the rest first. */
export function defaultMode(entry: VoiceEntry, can: ProjectDetail['can']): VoiceMode {
  if (entry === 'fresh') return 'all';
  return can?.synth?.rest === true ? 'rest' : 'restart';
}

/** The mode a press starts: the retry rule when retrying, and a default when the held mode is not allowed (a partial run after the key popup). */
export function settleMode(detail: ProjectDetail, mode: VoiceMode, retry: boolean): VoiceMode {
  const next = retry ? tryAgainMode(detail.can, mode) : mode;
  return chooseKind(detail.can, next) === null ? defaultMode(entryOf(detail), detail.can) : next;
}

/** The radios, in the catalog's order: [model id, label]. For `local` (starter packs), shows only ready starter models,
 * or the first starter model (`local-kokoro`) alone when zero starter models are ready. Prefers dynamic `model_labels`. */
export function radioModels(catalog: Catalog): { id: string; label: string }[] {
  return Object.values(catalog.providers).flatMap((spec) => {
    let models = spec.models;
    if (spec.id === 'local' && spec.models.length > 0) {
      const ready = spec.models.filter((id) => spec.installed?.[id] === true);
      models = ready.length > 0 ? ready : [spec.models[0]];
    }
    const items = models.map((id) => ({ id, label: spec.model_labels?.[id] ?? MODEL_LABELS[id] ?? id }));
    if (spec.accepts_custom_model === true) {
      items.push({ id: OPENROUTER_CUSTOM_SENTINEL, label: VOICE_WORDS.otherOpenRouterModel });
    }
    return items;
  });
}

/** Sentinel radio value for the free-form OpenRouter model escape hatch. */
export const OPENROUTER_CUSTOM_SENTINEL = '__openrouter_custom__';

const OPENROUTER_MODEL_RE = /^[A-Za-z0-9._-]+\/[A-Za-z0-9._:-]+$/;

/** Valid OpenRouter `author/slug` model ID check, rejecting `..` in either segment. */
export function isOpenRouterModelId(value: string): boolean {
  if (!OPENROUTER_MODEL_RE.test(value)) return false;
  const [author, slug] = value.split('/');
  return !author.includes('..') && !slug.includes('..');
}

export function providerOf(catalog: Catalog, modelId: string): Catalog['providers'][string] | null {
  const providers = Object.values(catalog.providers);
  const exact = providers.find((spec) => spec.models.includes(modelId));
  if (exact !== undefined) return exact;
  if (modelId === OPENROUTER_CUSTOM_SENTINEL || isOpenRouterModelId(modelId)) {
    return providers.find((spec) => spec.accepts_custom_model === true) ?? null;
  }
  return null;
}

/** The key names a provider needs (names the UI does not know are dropped). */
export function neededKeys(spec: Catalog['providers'][string] | null): KeyName[] {
  return (spec?.env_names ?? []).filter((name): name is KeyName => (KEY_NAMES as readonly string[]).includes(name));
}

/** Scene and character counts for the cost line, from the same `snapshotFor` the confirmation uses. The voice here is a
 * placeholder that only satisfies the builder; it is never sent. Null when the snapshot cannot be built. */
export function costFor(detail: ProjectDetail, mode: VoiceMode, modelId: string): { scenes: number; characters: number } | null {
  try {
    const shot = snapshotFor('synth', mode, detail, undefined, modelId, { voice: 'counts only' });
    return { scenes: shot.scenes ?? 0, characters: shot.characters ?? 0 };
  } catch {
    return null;
  }
}
