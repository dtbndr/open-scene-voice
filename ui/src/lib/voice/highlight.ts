// Pure rules for the Review highlight and the play-through (WS58 slice C).
import type { ProjectDetail } from '$lib/api/types';

/** The index of the line being spoken at `timeMs`, or null. The previous TIMED line stays lit until the next timed line
 * starts (and the last one until the audio ends); a line without a start is never lit; before the first start nothing is. */
export function litLine(lines: readonly { start_ms: number | null }[], timeMs: number): number | null {
  let lit: number | null = null;
  lines.forEach((line, index) => {
    if (line.start_ms !== null && line.start_ms <= timeMs) lit = index;
  });
  return lit;
}

/** The next voiced scene after `from`, in script order, or null (unvoiced scenes are skipped). */
export function nextVoiced(scenes: readonly { ordinal: number; voiced: boolean }[], from: number): number | null {
  const ordered = [...scenes].sort((a, b) => a.ordinal - b.ordinal);
  return ordered.find((scene) => scene.voiced && scene.ordinal > from)?.ordinal ?? null;
}

/** What decides whether the stored timings are worth reading again: the line-marker state and which scenes are stale. */
export function markersKey(detail: ProjectDetail): string {
  const markers = detail.line_markers;
  return markers ? `${markers.state}|${markers.stale_scenes.join(',')}` : 'none';
}
