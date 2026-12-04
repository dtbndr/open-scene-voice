// Which steps the strip offers and which it shows as done, from one GET /api/projects/{id} answer (no API change).
// `script.state` is not serialized, and `ProjectDetail.script` has an index signature: only `ok` is read, typed below.
import type { ProjectDetail } from '../api/types';

export type StepId = 'script' | 'voice' | 'review' | 'pack';
export interface StepState {
  done: boolean;
  available: boolean;
}
export type StepStates = Record<StepId, StepState>;

export const STEP_ORDER: readonly StepId[] = ['script', 'voice', 'review', 'pack'];

export function stepStates(detail: ProjectDetail, approved: ReadonlySet<number> = new Set()): StepStates {
  const scriptOk: boolean = detail.script.ok === true;
  const scenes = detail.audio?.scenes ?? [];
  // The server's rule (`_every_scene_voiced`, which also gates `can.pack`): a changed text is a note on Review, never a lock.
  const voiceDone = scriptOk && scenes.length > 0 && scenes.every((scene) => scene.voiced);
  // Review is done when the user has marked every voiced scene "Sounds good" (kept in memory by the detail store).
  const reviewDone = voiceDone && scenes.every((scene) => !scene.voiced || approved.has(scene.ordinal));
  return {
    script: { done: scriptOk, available: true },
    voice: { done: voiceDone, available: scriptOk },
    review: { done: reviewDone, available: voiceDone },
    pack: { done: detail.pack?.timeline === true || detail.pack?.manifest === true, available: detail.can?.pack === true }
  };
}
