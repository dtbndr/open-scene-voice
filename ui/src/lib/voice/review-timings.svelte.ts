// Review's per-line timings and the lit line (WS58 slice C). The lines are the route's own (never the plan body split on the
// client); a scene the route leaves out (stale, unvoiced, unreadable) has none and shows today's text with no highlight. They
// are read on load and again whenever `line_markers` changes (a redo end) or an own align ends done (`refresh`).
import type { api } from '$lib/api/client';
import type { ProjectDetail, ScenesTimings } from '$lib/api/types';
import type { Player } from '$lib/player.svelte';
import { litLine, markersKey } from './highlight';

export interface TimingsDeps {
  api: Partial<Pick<typeof api, 'timings'>>;
  id: () => string;
  visit: () => number;
  stale: (visit: number, mine: string) => boolean;
  scene: () => number;
  player: Player;
}

export class ReviewTimings {
  data = $state.raw<ScenesTimings | null>(null);
  readonly #deps: TimingsDeps;
  #key: string | null = null;
  #sequence = 0; // the newest read wins within a visit: an older answer that lands late is dropped
  constructor(deps: TimingsDeps) {
    this.#deps = deps;
  }

  /** Another project: nothing of the old one is kept. */
  follow(): void {
    this.data = null;
    this.#key = null;
    this.#sequence++; // a read still in flight for the old project lands nowhere
  }

  /** Every detail the page reads comes through here; a changed `line_markers` reads the timings again. */
  sync(detail: ProjectDetail): void {
    const key = markersKey(detail);
    if (key === this.#key) return;
    this.#key = key;
    void this.#fetch();
  }

  /** An own align ended done: the stored timings are new even when `line_markers` kept its key (fresh before and after). */
  refresh(): void {
    void this.#fetch();
  }

  /** The lines of the scene on show, or null. */
  get lines(): { text: string; start_ms: number | null; first_word_unheard?: boolean }[] | null {
    const lines = this.data?.scenes.find((scene) => scene.ordinal === this.#deps.scene())?.lines;
    return lines && lines.length > 0 ? lines : null;
  }

  /** The line being spoken: only while this scene is the one loaded in the player. */
  get lit(): number | null {
    const lines = this.lines;
    if (lines === null || this.#deps.player.ordinal !== this.#deps.scene()) return null;
    return litLine(lines, this.#deps.player.timeMs);
  }

  async #fetch(): Promise<void> {
    const mine = this.#deps.id();
    const visit = this.#deps.visit();
    const sequence = ++this.#sequence;
    let answer: ScenesTimings | null = null;
    try {
      answer = (await this.#deps.api.timings?.(mine)) ?? null;
    } catch {
      answer = null; // no highlight, no new error screen
    }
    if (!this.#deps.stale(visit, mine) && sequence === this.#sequence) this.data = answer;
  }
}
