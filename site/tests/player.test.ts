import { existsSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it, vi } from 'vitest';
import {
  DEMO_POSTER_PATH,
  DEMO_VIDEO_PATH,
  SCENES,
  VOICES,
  audioPathFor,
  highlightedWordCount,
  type VoiceId
} from '../src/lib/samples';
import { createMediaCoordinator, createVoicePlayer } from '../src/lib/player.svelte';

const staticRoot = resolve(dirname(fileURLToPath(import.meta.url)), '../static');

describe('P0/P1 sample catalog and asset integrity', () => {
  it('P0: defines all 5 voices and 5 scenes with existing static audio, image, and demo video assets', () => {
    const expectedVoices: VoiceId[] = ['algenib', 'charon', 'gacrux', 'kore', 'sulafat'];
    expect(VOICES.map((v) => v.id).sort()).toEqual(expectedVoices);
    expect(SCENES).toHaveLength(5);

    for (const voice of VOICES) {
      expect(voice.durationsSec).toHaveLength(5);
      for (const scene of SCENES) {
        const audioPath = audioPathFor(voice.id, scene.index);
        expect(audioPath.startsWith('/audio/')).toBe(true);
        expect(existsSync(join(staticRoot, audioPath))).toBe(true);
      }
    }

    for (const scene of SCENES) {
      expect(scene.imagePath).toBe(`/img/scene-${scene.number}.webp`);
      expect(existsSync(join(staticRoot, scene.imagePath))).toBe(true);
      expect(scene.words.length).toBeGreaterThan(0);
      expect(scene.wordEnds).toHaveLength(scene.words.length);
    }

    expect(DEMO_VIDEO_PATH).toBe('/video/resolve-import.mp4');
    expect(DEMO_POSTER_PATH).toBe('/video/resolve-import.jpg');
    expect(existsSync(join(staticRoot, DEMO_VIDEO_PATH))).toBe(true);
    expect(existsSync(join(staticRoot, DEMO_POSTER_PATH))).toBe(true);
  });
});

describe('P0/P1 playback state machine', () => {
  it('P0: switches across all 5 voices while preserving scene index and updating audio path', () => {
    const coordinator = createMediaCoordinator();
    const player = createVoicePlayer(coordinator);
    const voiceIds: VoiceId[] = ['algenib', 'charon', 'gacrux', 'kore', 'sulafat'];

    player.selectScene(2);
    expect(player.sceneIndex).toBe(2);

    for (const id of voiceIds) {
      player.selectVoice(id);
      expect(player.voice?.id).toBe(id);
      expect(player.sceneIndex).toBe(2);
      expect(player.loaded).toBe(true);
      expect(player.playing).toBe(true);
      expect(player.audioPath).toBe(`/audio/${id}/003.mp3`);
    }

    // Re-selecting the active playing voice pauses it
    player.selectVoice('sulafat');
    expect(player.playing).toBe(false);
    player.destroy();
  });

  it('P0: switches across scenes 1–5 and toggles play/pause on the active scene', () => {
    const coordinator = createMediaCoordinator();
    const player = createVoicePlayer(coordinator);

    for (let i = 0; i < 5; i++) {
      player.selectScene(i);
      expect(player.sceneIndex).toBe(i);
      expect(player.loaded).toBe(true);
      expect(player.playing).toBe(true);
      expect(player.audioPath).toBe(`/audio/${player.voice?.id}/00${i + 1}.mp3`);
    }

    // Clicking active scene pauses, clicking again resumes
    player.selectScene(4);
    expect(player.playing).toBe(false);
    player.selectScene(4);
    expect(player.playing).toBe(true);
    player.destroy();
  });

  it('P0: handles play/pause transitions from idle, playing, and paused states', () => {
    const coordinator = createMediaCoordinator();
    const player = createVoicePlayer(coordinator);

    expect(player.loaded).toBe(false);
    expect(player.playing).toBe(false);

    player.togglePlay();
    expect(player.loaded).toBe(true);
    expect(player.playing).toBe(true);

    player.togglePlay();
    expect(player.playing).toBe(false);

    player.togglePlay();
    expect(player.playing).toBe(true);

    player.pause();
    expect(player.playing).toBe(false);
    player.destroy();
  });

  it('P1: compare-scene-1-across-voices auto-advances through all 5 voices then stops', () => {
    const coordinator = createMediaCoordinator();
    const player = createVoicePlayer(coordinator);

    player.selectScene(3);
    player.startCompare();
    expect(player.compareMode).toBe(true);
    expect(player.sceneIndex).toBe(0);
    expect(player.voiceIndex).toBe(0);
    expect(player.playing).toBe(true);

    const visited: number[] = [player.voiceIndex];
    for (let step = 1; step < 5; step++) {
      player.onEnded();
      expect(player.compareMode).toBe(true);
      expect(player.sceneIndex).toBe(0);
      expect(player.playing).toBe(true);
      visited.push(player.voiceIndex);
    }
    expect(visited).toEqual([0, 1, 2, 3, 4]);

    // After the 5th voice ends, compare stops
    player.onEnded();
    expect(player.compareMode).toBe(false);
    expect(player.playing).toBe(false);
    player.destroy();
  });

  it('P1: scene-to-scene auto-advance plays scenes 1..5 in order then finishes', () => {
    const coordinator = createMediaCoordinator();
    const player = createVoicePlayer(coordinator);

    player.selectScene(0);
    const visited: number[] = [player.sceneIndex];
    for (let step = 1; step < 5; step++) {
      player.onEnded();
      expect(player.playing).toBe(true);
      visited.push(player.sceneIndex);
    }
    expect(visited).toEqual([0, 1, 2, 3, 4]);

    // Ending scene 5 stops playback and leaves progress at end
    player.onEnded();
    expect(player.playing).toBe(false);
    expect(player.sceneIndex).toBe(4);
    expect(player.highlightedWords).toBe(SCENES[4]?.words.length);
    player.destroy();
  });

  it.each([
    { label: 'start (0s)', currentTime: 0, duration: 20, check: (n: number) => expect(n).toBe(0) },
    {
      label: 'mid-clip',
      currentTime: 10,
      duration: 20,
      check: (n: number, total: number) => {
        expect(n).toBeGreaterThan(0);
        expect(n).toBeLessThan(total);
      }
    },
    {
      label: 'end-of-clip',
      currentTime: 20,
      duration: 20,
      check: (n: number, total: number) => expect(n).toBe(total)
    },
    {
      label: 'zero duration',
      currentTime: 5,
      duration: 0,
      check: (n: number) => expect(n).toBe(0)
    }
  ])('P1: proportional word-highlight index bounds ($label)', ({ currentTime, duration, check }) => {
    const wordEnds = [0.25, 0.5, 0.75, 1.0];
    const count = highlightedWordCount(wordEnds, currentTime, duration);
    check(count, wordEnds.length);
  });

  it('P0: coordinates video/audio mutual exclusion in both directions', () => {
    const coordinator = createMediaCoordinator();
    const player = createVoicePlayer(coordinator);
    const muteDemo = vi.fn();
    const unsubMute = coordinator.onMuteDemo(muteDemo);

    // Enabling demo sound while audio is playing pauses audio
    player.play();
    expect(player.playing).toBe(true);
    coordinator.notifyDemoSoundOn();
    expect(coordinator.demoSoundOn).toBe(true);
    expect(player.playing).toBe(false);

    // Starting audio playback while demo sound is on mutes demo video
    muteDemo.mockClear();
    player.play();
    expect(player.playing).toBe(true);
    expect(coordinator.demoSoundOn).toBe(false);
    expect(muteDemo).toHaveBeenCalledTimes(1);

    unsubMute();
    player.destroy();
  });

  it('P1: increments clipRevision and resets currentTimeSec on startCompare and paused active voice re-select', () => {
    const coordinator = createMediaCoordinator();
    const player = createVoicePlayer(coordinator);

    expect(player.clipRevision).toBe(0);

    // Start playing Voice 0 / Scene 1 and advance mid-clip
    player.play();
    const revAfterPlay = player.clipRevision;
    expect(revAfterPlay).toBeGreaterThan(0);
    player.updateTime(10);
    expect(player.currentTimeSec).toBe(10);

    // startCompare() while already on Voice 0 / Scene 1 must bump clipRevision and reset to 0
    player.startCompare();
    const revAfterCompare = player.clipRevision;
    expect(revAfterCompare).toBeGreaterThan(revAfterPlay);
    expect(player.currentTimeSec).toBe(0);
    expect(player.compareMode).toBe(true);
    expect(player.playing).toBe(true);

    // Advance, pause, then re-select the paused active voice: must bump clipRevision and reset to 0
    player.updateTime(8);
    player.pause();
    expect(player.playing).toBe(false);
    player.selectVoice(0);
    expect(player.clipRevision).toBeGreaterThan(revAfterCompare);
    expect(player.currentTimeSec).toBe(0);
    expect(player.playing).toBe(true);

    player.destroy();
  });
});
