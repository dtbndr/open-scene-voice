import {
  SCENES,
  VOICES,
  audioPathFor,
  highlightedWordCount,
  type SampleScene,
  type SampleVoice,
  type VoiceId
} from './samples';

export interface MediaCoordinator {
  readonly demoSoundOn: boolean;
  onPauseAudio(cb: () => void): () => void;
  onMuteDemo(cb: () => void): () => void;
  notifyAudioPlay(): void;
  notifyDemoSoundOn(): void;
  notifyDemoSoundOff(): void;
}

export interface VoicePlayer {
  readonly voiceIndex: number;
  readonly sceneIndex: number;
  readonly loaded: boolean;
  readonly playing: boolean;
  readonly compareMode: boolean;
  readonly clipRevision: number;
  readonly currentTimeSec: number;
  readonly durationSec: number;
  readonly volume: number;
  readonly voice: SampleVoice;
  readonly scene: SampleScene;
  readonly audioPath: string;
  readonly progress: number;
  readonly highlightedWords: number;
  selectVoice(voiceIndexOrId: number | VoiceId): void;
  selectScene(index: number): void;
  togglePlay(): void;
  play(): void;
  pause(): void;
  previousScene(): void;
  nextScene(): void;
  startCompare(): void;
  updateTime(timeSec: number, actualDurationSec?: number): void;
  seek(timeSec: number): void;
  setVolume(vol: number): void;
  onEnded(): void;
  destroy(): void;
}

export function createMediaCoordinator(): MediaCoordinator {
  let demoSoundOn = $state(false);
  const pauseAudioListeners = new Set<() => void>();
  const muteDemoListeners = new Set<() => void>();

  return {
    get demoSoundOn() {
      return demoSoundOn;
    },
    onPauseAudio(cb) {
      pauseAudioListeners.add(cb);
      return () => {
        pauseAudioListeners.delete(cb);
      };
    },
    onMuteDemo(cb) {
      muteDemoListeners.add(cb);
      return () => {
        muteDemoListeners.delete(cb);
      };
    },
    notifyAudioPlay() {
      demoSoundOn = false;
      for (const cb of muteDemoListeners) {
        cb();
      }
    },
    notifyDemoSoundOn() {
      demoSoundOn = true;
      for (const cb of pauseAudioListeners) {
        cb();
      }
    },
    notifyDemoSoundOff() {
      demoSoundOn = false;
    }
  };
}

export const mediaCoordinator = createMediaCoordinator();

function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, value));
}

export function createVoicePlayer(coordinator: MediaCoordinator = mediaCoordinator): VoicePlayer {
  let voiceIndex = $state(0);
  let sceneIndex = $state(0);
  let loaded = $state(false);
  let playing = $state(false);
  let compareMode = $state(false);
  let clipRevision = $state(0);
  let currentTimeSec = $state(0);
  let durationSec = $state(VOICES[0].durationsSec[0]);
  let volume = $state(0.8);

  const voice = $derived(VOICES[voiceIndex]);
  const scene = $derived(SCENES[sceneIndex]);
  const audioPath = $derived(audioPathFor(voice.id, sceneIndex));
  const progress = $derived(durationSec > 0 ? clamp(currentTimeSec / durationSec, 0, 1) : 0);
  const highlightedWords = $derived(
    highlightedWordCount(scene.wordEnds, currentTimeSec, durationSec)
  );

  function loadClip(nextVoiceIndex: number, nextSceneIndex: number, autoplay: boolean): void {
    voiceIndex = nextVoiceIndex;
    sceneIndex = nextSceneIndex;
    loaded = true;
    clipRevision += 1;
    currentTimeSec = 0;
    durationSec = VOICES[nextVoiceIndex].durationsSec[nextSceneIndex];
    playing = autoplay;
    if (autoplay) {
      coordinator.notifyAudioPlay();
    }
  }

  const unsubPause = coordinator.onPauseAudio(() => {
    if (playing) {
      playing = false;
    }
  });

  return {
    get voiceIndex() {
      return voiceIndex;
    },
    get sceneIndex() {
      return sceneIndex;
    },
    get loaded() {
      return loaded;
    },
    get playing() {
      return playing;
    },
    get compareMode() {
      return compareMode;
    },
    get clipRevision() {
      return clipRevision;
    },
    get currentTimeSec() {
      return currentTimeSec;
    },
    get durationSec() {
      return durationSec;
    },
    get volume() {
      return volume;
    },
    get voice() {
      return voice;
    },
    get scene() {
      return scene;
    },
    get audioPath() {
      return audioPath;
    },
    get progress() {
      return progress;
    },
    get highlightedWords() {
      return highlightedWords;
    },
    selectVoice(voiceIndexOrId) {
      const nextIndex =
        typeof voiceIndexOrId === 'number'
          ? voiceIndexOrId
          : VOICES.findIndex((v) => v.id === voiceIndexOrId);
      if (nextIndex < 0 || nextIndex >= VOICES.length) return;
      compareMode = false;
      if (nextIndex === voiceIndex && loaded && playing) {
        playing = false;
        return;
      }
      loadClip(nextIndex, sceneIndex, true);
    },
    selectScene(index) {
      if (index < 0 || index >= SCENES.length) return;
      compareMode = false;
      if (index === sceneIndex && loaded) {
        playing = !playing;
        if (playing) {
          coordinator.notifyAudioPlay();
        }
        return;
      }
      loadClip(voiceIndex, index, true);
    },
    togglePlay() {
      if (!loaded) {
        loadClip(voiceIndex, sceneIndex, true);
        return;
      }
      playing = !playing;
      if (playing) {
        coordinator.notifyAudioPlay();
      }
    },
    play() {
      if (!loaded) {
        loadClip(voiceIndex, sceneIndex, true);
        return;
      }
      playing = true;
      coordinator.notifyAudioPlay();
    },
    pause() {
      playing = false;
    },
    previousScene() {
      compareMode = false;
      if (loaded && currentTimeSec > 3) {
        clipRevision += 1;
        currentTimeSec = 0;
        return;
      }
      const prevIndex = Math.max(0, sceneIndex - 1);
      const shouldPlay = !loaded || playing;
      loadClip(voiceIndex, prevIndex, shouldPlay);
    },
    nextScene() {
      compareMode = false;
      if (sceneIndex < SCENES.length - 1) {
        loadClip(voiceIndex, sceneIndex + 1, true);
      }
    },
    startCompare() {
      compareMode = true;
      loadClip(0, 0, true);
    },
    updateTime(timeSec, actualDurationSec) {
      if (
        actualDurationSec !== undefined &&
        Number.isFinite(actualDurationSec) &&
        actualDurationSec > 0
      ) {
        durationSec = actualDurationSec;
      }
      currentTimeSec = clamp(timeSec, 0, durationSec);
    },
    seek(timeSec) {
      currentTimeSec = clamp(timeSec, 0, durationSec);
    },
    setVolume(vol) {
      volume = clamp(vol, 0, 1);
    },
    onEnded() {
      if (compareMode) {
        if (voiceIndex < VOICES.length - 1) {
          loadClip(voiceIndex + 1, 0, true);
          return;
        }
        compareMode = false;
        playing = false;
        currentTimeSec = 0;
        return;
      }
      if (sceneIndex < SCENES.length - 1) {
        loadClip(voiceIndex, sceneIndex + 1, true);
        return;
      }
      playing = false;
      currentTimeSec = durationSec;
    },
    destroy() {
      unsubPause();
    }
  };
}
