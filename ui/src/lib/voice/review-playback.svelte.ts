// Review's play-through (rule 18, WS58 slice C): choosing a scene in the list plays it at once and, when it ends, plays on
// through the voiced scenes after it. Prev and Next halt it (no autoplay); pause, stop, leaving the page and a redo halt it
// too. The chain lives in the `onended` of the current start, so any later start (a user change) replaces it by itself.
import type { Player } from '$lib/player.svelte';
import { nextVoiced } from './highlight';

export interface PlaybackDeps {
  player: Player;
  scenes: () => readonly { ordinal: number; voiced: boolean }[];
  /** The audio address of a scene, or null when it has none to play. */
  urlFor: (ordinal: number) => string | null;
  /** Make a scene the active one (the list, the text and the highlight follow it). */
  show: (ordinal: number) => void;
  /** The audio was refused as out of date. */
  stale: () => void;
}

export class ReviewPlayback {
  readonly #deps: PlaybackDeps;
  constructor(deps: PlaybackDeps) {
    this.#deps = deps;
  }

  /** A list select: show the scene and play it, chaining on. An unvoiced scene is shown and silences the current audio. */
  select(ordinal: number): void {
    this.#deps.show(ordinal);
    this.#play(ordinal, true);
  }

  /** The Play / Pause button of the scene on show: plays this scene alone. */
  toggle(ordinal: number): void {
    const url = this.#deps.urlFor(ordinal);
    if (url !== null) this.#deps.player.toggle(ordinal, url, { onerror: () => this.#failed() });
  }

  /** Prev, Next, leaving the page, a redo: stop the audio and the chain. */
  halt(): void {
    this.#deps.player.stop();
  }

  #play(ordinal: number, chain: boolean): void {
    const url = this.#deps.urlFor(ordinal);
    if (url === null) return this.#deps.player.stop();
    this.#deps.player.start(ordinal, url, { onended: chain ? () => this.#advance(ordinal) : undefined, onerror: () => this.#failed() });
  }

  #advance(from: number): void {
    const next = nextVoiced(this.#deps.scenes(), from);
    if (next === null) return;
    this.#deps.show(next); // no stop: the chain goes on
    this.#play(next, true);
  }

  #failed(): void {
    this.#deps.stale();
  }
}
