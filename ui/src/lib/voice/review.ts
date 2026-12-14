// The review screen's pure rules: the scene notes, the Redo state, Prev and Next, and the redo wording.
// Wording approved by the owner 2026-11-21 (WS47); "Redo this scene" and the replace sentence come from the spec.
import type { AudioScene, AudioSettings, Catalog, ProjectDetail } from '../api/types';
import { PROGRESS_WORDS, isLocal, modelLabel, providerOf } from './flow';

export const REVIEW_WORDS = {
  title: 'Review',
  previous: 'Previous scene',
  next: 'Next scene',
  approve: 'Sounds good',
  redo: 'Redo this scene', // approved
  nextPack: 'Next: Pack', // approved
  notVoiced: 'This scene is not voiced yet.',
  wavChanged: 'The audio file for this scene is not the one SceneVoice made.',
  textChanged: 'The text of this scene has changed since it was voiced.',
  busy: 'SceneVoice is busy with another job. Redo works again when it finishes.',
  confirmTitle: 'Redo this scene?',
  confirmQuota: 'This uses your provider quota for this one scene.',
  confirm: 'Redo scene',
  back: 'Back',
  stopped: 'Stopped. The scene being voiced at the moment you stopped may still have used quota.',
  checkDetails: 'Check my details',
  noMarker: 'no marker', // beside a line that has no marker, in the text of the scene
  position: 'Position in this scene', // the seek control of the scene player
  firstWordUnheard: 'first word not heard'
} as const;

/** The badge beside one line of the voiced text, or null for none. */
export function lineBadge(line: { start_ms: number | null; first_word_unheard?: boolean }): string | null {
  if (line.start_ms === null) return REVIEW_WORDS.noMarker;
  return line.first_word_unheard ? REVIEW_WORDS.firstWordUnheard : null;
}

/** "This replaces the current audio for scene 2." (approved). */
export function replaceLine(ordinal: number): string {
  return `This replaces the current audio for scene ${ordinal}.`;
}

/** "Voice: af_heart, Local — Kokoro" from the recorded settings; a part the record lacks is left out. */
export function settingsLine(settings: AudioSettings | null | undefined, catalog?: Catalog | null): string {
  const dynamic = settings?.model && catalog ? providerOf(catalog, settings.model)?.model_labels?.[settings.model] : undefined;
  const model = !settings?.model
    ? null
    : dynamic ??
      (settings.model === 'local-custom' && settings.custom_model
        ? `Local — Custom (${settings.custom_model})`
        : modelLabel(catalog, settings.model, true));
  const parts = [settings?.voice, model].filter(Boolean);
  return `Voice: ${parts.join(', ')}`;
}

/** A plain note only for an explicit false; null (unvoiced or unrecorded) never shows one and never hides the scene. */
export function sceneNotes(entry: Pick<AudioScene, 'wav_matches_record' | 'text_matches'> | undefined): string[] {
  const notes: string[] = [];
  if (entry?.wav_matches_record === false) notes.push(REVIEW_WORDS.wavChanged);
  if (entry?.text_matches === false) notes.push(REVIEW_WORDS.textChanged);
  return notes;
}

// PROPOSED (owner gate): shown beside the voiced text when text_matches is null (no witness yet, common before Pack).
export const TEXT_NOT_CHECKED = 'This is the script text. SceneVoice has not checked it against the audio yet.';

/** The text voiced for this scene (the plan body when not checked yet); null when the scene is unvoiced. */
export function voicedText(entry: Pick<AudioScene, 'voiced_text'> | undefined): string | null {
  return entry?.voiced_text ?? null;
}

// PROPOSED (owner gate): the scene list's name and each scene's state in it (WS57 slice F). A marked scene reuses
// REVIEW_WORDS.approve ("Sounds good").
export const SCENE_LIST_WORDS = {
  title: 'Scenes',
  notVoiced: 'Not voiced',
  changed: 'Changed',
  unmarked: 'Not marked'
} as const;

export type SceneState = 'approved' | 'notVoiced' | 'changed' | 'unmarked';

/** One scene's state in the list: unvoiced first, then a changed file or text (a warning outranks a mark), then the mark. */
export function sceneState(entry: Pick<AudioScene, 'voiced' | 'wav_matches_record' | 'text_matches'> | undefined, approved: boolean): SceneState {
  if (!entry?.voiced) return 'notVoiced';
  if (sceneNotes(entry).length > 0) return 'changed';
  return approved ? 'approved' : 'unmarked';
}

/** `aligning`: this page's own align holds the slot, so Redo is greyed without the busy note. */
export type RedoState = 'hidden' | 'busy' | 'aligning' | 'ready';

/** Redo follows the server's `can`; another job running greys it. The page never derives availability. */
export function redoState(can: ProjectDetail['can'], foreignBusy: boolean, ownAlign = false): RedoState {
  if (can?.synth_scene !== true) return 'hidden';
  if (ownAlign) return 'aligning';
  return foreignBusy ? 'busy' : 'ready';
}

/** The scene after (+1) or before (-1) the current one in the script's own numbers; null at either end. */
export function stepScene(ordinals: readonly number[], current: number, step: 1 | -1): number | null {
  return ordinals[ordinals.indexOf(current) + step] ?? null;
}

/** Format milliseconds as M:SS for the review player clock; negative or non-finite values clamp to 0:00. */
export function formatClock(ms: number): string {
  const safe = Number.isFinite(ms) && ms > 0 ? ms : 0;
  const totalSeconds = Math.floor(safe / 1000);
  return `${Math.floor(totalSeconds / 60)}:${String(totalSeconds % 60).padStart(2, '0')}`;
}

/**
 * The quota-bearing sentences of a one-scene redo, judged by the run's own model (never the picker). A local model is free and
 * shows none; an empty or unknown model, or no catalog yet, keeps the paid wording (a free claim that could be false is never shown).
 */
export function runWords(catalog: Catalog | null, model: string | null | undefined) {
  const free = catalog !== null && !!model && isLocal(providerOf(catalog, model));
  return {
    free,
    cancelNote: free ? null : PROGRESS_WORDS.cancelNote,
    confirmQuota: free ? null : REVIEW_WORDS.confirmQuota,
    stopped: free ? 'Stopped.' : REVIEW_WORDS.stopped // the free redo's stopped sentence, no quota
  };
}
