// Pure markup warning derivation and concise notice builders for Voice, Review, and Audition.
import type { Catalog, ModelMarkupCapabilities, ProjectDetail, SceneMarkup } from '../api/types';
import { isLocal, providerOf, type VoiceMode } from './flow';

export interface PauseSplitSummary {
  readonly scenes: number;
  readonly requests: number;
}

export interface MarkupWarnings {
  readonly unsupportedTags: readonly string[];
  readonly pauseSplit: PauseSplitSummary | null;
}

export const FALLBACK_MARKUP_CAPS: ModelMarkupCapabilities = Object.freeze({
  native_pauses: false,
  cues: Object.freeze([] as string[]) as string[],
  spans: Object.freeze([] as string[]) as string[]
});

export const EMPTY_MARKUP_WARNINGS: MarkupWarnings = Object.freeze({
  unsupportedTags: Object.freeze([]),
  pauseSplit: null
});

/** Look up native markup capabilities for `modelId`, falling back to no native pauses, cues, or spans. */
export function markupCapabilitiesFor(catalog: Catalog | null | undefined, modelId: string): ModelMarkupCapabilities {
  if (!catalog || !modelId) return FALLBACK_MARKUP_CAPS;
  const spec = providerOf(catalog, modelId);
  return spec?.markup_by_model?.[modelId] ?? FALLBACK_MARKUP_CAPS;
}

/**
 * Derive deduplicated first-seen unsupported tags and hosted pause-split counts for `scenes` under `modelId`.
 * Local models and hosted native-pause models never produce a pause-split warning.
 */
export function deriveMarkupWarnings(
  scenes: readonly { markup?: SceneMarkup }[],
  catalog: Catalog | null | undefined,
  modelId: string
): MarkupWarnings {
  if (!modelId || scenes.length === 0) return EMPTY_MARKUP_WARNINGS;
  const spec = catalog ? providerOf(catalog, modelId) : null;
  const caps = markupCapabilitiesFor(catalog, modelId);
  const supported = new Set<string>([...caps.cues, ...caps.spans]);
  const seen = new Set<string>();
  const unsupportedTags: string[] = [];
  for (const scene of scenes) {
    for (const tag of scene.markup?.tags ?? []) {
      if (!supported.has(tag) && !seen.has(tag)) {
        seen.add(tag);
        unsupportedTags.push(tag);
      }
    }
  }
  const splitScenes = scenes.filter((scene) => (scene.markup?.pause_requests ?? 1) > 1);
  const pauseSplit: PauseSplitSummary | null =
    isLocal(spec) || caps.native_pauses || splitScenes.length === 0
      ? null
      : Object.freeze({
          scenes: splitScenes.length,
          requests: splitScenes.reduce((sum, scene) => sum + (scene.markup?.pause_requests ?? 1), 0)
        });
  if (unsupportedTags.length === 0 && pauseSplit === null) return EMPTY_MARKUP_WARNINGS;
  return Object.freeze({
    unsupportedTags: Object.freeze(unsupportedTags),
    pauseSplit
  });
}

/** Pending scenes for Project Voice: unvoiced scenes for `rest`, all scenes for `all` / `restart`. */
export function targetScenesForVoice(
  detail: ProjectDetail | null | undefined,
  mode: VoiceMode
): ProjectDetail['script']['scenes'] {
  if (!detail) return [];
  if (mode !== 'rest') return detail.script.scenes;
  const voiced = new Set((detail.audio?.scenes ?? []).filter((entry) => entry.voiced).map((entry) => entry.ordinal));
  return detail.script.scenes.filter((scene) => !voiced.has(scene.ordinal));
}

/** Single target scene for Review redo. */
export function targetSceneForReview(
  detail: ProjectDetail | null | undefined,
  ordinal: number
): ProjectDetail['script']['scenes'] {
  if (!detail) return [];
  return detail.script.scenes.filter((scene) => scene.ordinal === ordinal);
}

export function hasMarkupWarnings(warnings: MarkupWarnings | null | undefined): boolean {
  return Boolean(warnings && (warnings.unsupportedTags.length > 0 || warnings.pauseSplit !== null));
}

export function unsupportedTagsMessage(tags: readonly string[], modelName?: string): string | null {
  if (tags.length === 0) return null;
  const subject = modelName || 'This model';
  const list = tags.map((tag) => `{{${tag}}}`).join(', ');
  const pronoun = tags.length === 1 ? 'it' : 'they';
  return `${subject} does not support ${list}; ${pronoun} will be ignored.`;
}

export type PauseSplitScope = 'scenes' | 'scene' | 'sample';

export function pauseSplitMessage(pauseSplit: PauseSplitSummary | null, scope: PauseSplitScope = 'scenes'): string | null {
  if (!pauseSplit) return null;
  if (scope === 'sample') {
    return `Pauses in this sample will be stitched across ${pauseSplit.requests} hosted requests.`;
  }
  if (scope === 'scene') {
    return `Pauses in this scene will be stitched across ${pauseSplit.requests} hosted requests.`;
  }
  const sceneNoun = pauseSplit.scenes === 1 ? '1 scene' : `${pauseSplit.scenes} scenes`;
  return `Pauses in ${sceneNoun} will be stitched across ${pauseSplit.requests} hosted requests.`;
}

export function markupWarningLines(
  warnings: MarkupWarnings | null | undefined,
  options?: { modelName?: string; scope?: PauseSplitScope }
): string[] {
  if (!warnings) return [];
  const lines: string[] = [];
  const tagsLine = unsupportedTagsMessage(warnings.unsupportedTags, options?.modelName);
  if (tagsLine) lines.push(tagsLine);
  const splitLine = pauseSplitMessage(warnings.pauseSplit, options?.scope ?? 'scenes');
  if (splitLine) lines.push(splitLine);
  return lines;
}
