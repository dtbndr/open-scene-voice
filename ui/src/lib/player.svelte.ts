// The one audio player of the app (WS58 slice C). It owns the single audio that plays: which scene, playing or not, the
// current time. Starting any scene stops the current one first, so two audios never play at once. Voice and Review both
// drive it; only Review passes `onended` (its play-through). The browser's audio is injected so tests run without one.
export type AudioEventName = 'play' | 'pause' | 'ended' | 'timeupdate' | 'error' | 'durationchange';
export interface AudioLike {
  currentTime: number;
  readonly duration: number;
  play(): Promise<void> | void;
  pause(): void;
  addEventListener(type: AudioEventName, listener: () => void): void;
}
export type AudioFactory = (url: string) => AudioLike;
export interface StartOptions {
  /** Called when this start's audio reaches its end (Review's chain); dropped by pause, stop and any later start. */
  onended?: () => void;
  /** Called when the audio cannot be loaded (Review: the scene was voiced again). The player is idle afterwards. */
  onerror?: () => void;
}

const browserAudio: AudioFactory = (url) => new Audio(url) as unknown as AudioLike;

export class Player {
  /** The scene whose audio is loaded (playing or paused), or null. */
  ordinal = $state<number | null>(null);
  /** True only while the audio is really playing (set by its `play` event, so a refused play() never shows as playing). */
  playing = $state(false);
  timeMs = $state(0);
  durationMs = $state(0);
  readonly #factory: AudioFactory;
  #audio: AudioLike | null = null;
  #onended: (() => void) | null = null;
  constructor(factory: AudioFactory = browserAudio) {
    this.#factory = factory;
  }

  /** Play a scene from its start; whatever played before stops. */
  start(ordinal: number, url: string, options: StartOptions = {}): void {
    this.stop();
    let audio: AudioLike;
    try {
      audio = this.#factory(url);
    } catch {
      return; // not a playable address: nothing to play
    }
    this.#audio = audio;
    this.#onended = options.onended ?? null;
    this.ordinal = ordinal;
    const mine = (act: () => void) => () => {
      if (this.#audio === audio) act();
    };
    audio.addEventListener('play', mine(() => (this.playing = true)));
    audio.addEventListener('pause', mine(() => (this.playing = false)));
    audio.addEventListener('timeupdate', mine(() => (this.timeMs = audio.currentTime * 1000)));
    audio.addEventListener('durationchange', mine(() => (this.durationMs = Number.isFinite(audio.duration) ? audio.duration * 1000 : 0)));
    audio.addEventListener(
      'ended',
      mine(() => {
        const next = this.#onended;
        this.#reset();
        next?.();
      })
    );
    audio.addEventListener(
      'error',
      mine(() => {
        this.#reset();
        options.onerror?.();
      })
    );
    void Promise.resolve(audio.play()).catch(() => {
      if (this.#audio === audio) this.#reset(); // refused (autoplay policy, bad file): back to Play, nothing pretends to play
    });
  }

  /** The button of a scene: Pause while it plays, Play (resume, else start) otherwise. A resume never chains. */
  toggle(ordinal: number, url: string, options: StartOptions = {}): void {
    if (this.ordinal !== ordinal || this.#audio === null) return this.start(ordinal, url, options);
    if (this.playing) return this.pause();
    this.#onended = null;
    const audio = this.#audio;
    void Promise.resolve(audio.play()).catch(() => {
      if (this.#audio === audio) this.#reset();
    });
  }

  /** Pause in place; this also halts a chain (a paused scene that is resumed plays alone). */
  pause(): void {
    this.#onended = null;
    this.#audio?.pause();
  }

  /** Stop and forget the audio. */
  stop(): void {
    const audio = this.#audio;
    this.#reset();
    audio?.pause();
  }

  seek(ms: number): void {
    if (this.#audio === null) return;
    this.#audio.currentTime = ms / 1000;
    this.timeMs = ms;
  }

  #reset(): void {
    this.#audio = null;
    this.#onended = null;
    this.ordinal = null;
    this.playing = false;
    this.timeMs = 0;
    this.durationMs = 0;
  }
}

/** The app's one player. */
export const player = new Player();
