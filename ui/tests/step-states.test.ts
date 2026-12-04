// Step strip rules (WS55 decision 6). The P1 rule: the strip never offers a step the `can` flags (or the server's
// every-scene-voiced rule) refuse. One row per equivalence class.
import { describe, expect, it } from 'vitest';
import type { AudioScene, Can, ProjectDetail } from '../src/lib/api/types';
import { stepStates } from '../src/lib/steps/step-states';

const NO_CAN: Can = {
  synth: { all: false, rest: false, restart: false },
  synth_scene: false,
  align: false,
  beats: false,
  beats_redo: false,
  pack: false
};

function scene(ordinal: number, voiced: boolean, textMatches: boolean | null = true): AudioScene {
  return { ordinal, voiced, recorded: voiced, wav_matches_record: voiced ? true : null, text_matches: textMatches };
}

function detail(over: {
  scriptOk?: boolean;
  scenes?: AudioScene[];
  pack?: boolean;
  files?: { manifest: boolean; timeline: boolean };
  scriptExtra?: Record<string, unknown>;
}): ProjectDetail {
  return {
    script: { ok: over.scriptOk, revision: null, scenes: [], total_characters: 0, ...over.scriptExtra },
    audio: { scenes: over.scenes ?? [], extra_ordinals: [], record: null },
    can: { ...NO_CAN, pack: over.pack ?? false },
    pack: over.files ?? { manifest: false, timeline: false }
  };
}

const ALL_VOICED = [scene(1, true), scene(2, true)];

describe('stepStates', () => {
  it('locks everything after a script that is not ok, whatever the audio says', () => {
    const s = stepStates(detail({ scriptOk: false, scenes: ALL_VOICED }));
    expect(s.script).toEqual({ done: false, available: true });
    expect(s.voice).toEqual({ done: false, available: false });
    expect(s.review).toEqual({ done: false, available: false });
    expect(s.pack).toEqual({ done: false, available: false });
  });

  it('does not read script.state (it is not serialized): a state of "ok" without ok is not done', () => {
    const s = stepStates(detail({ scriptExtra: { state: 'ok' }, scenes: ALL_VOICED }));
    expect(s.script.done).toBe(false);
    expect(s.voice.available).toBe(false);
  });

  it('offers Voice but not Review when nothing is voiced (no scenes in the audio view)', () => {
    const s = stepStates(detail({ scriptOk: true }));
    expect(s.script.done).toBe(true);
    expect(s.voice).toEqual({ done: false, available: true });
    expect(s.review.available).toBe(false);
  });

  it('keeps Voice not done and Review locked while one scene is unvoiced', () => {
    const s = stepStates(detail({ scriptOk: true, scenes: [scene(1, true), scene(2, false)] }));
    expect(s.voice).toEqual({ done: false, available: true });
    expect(s.review.available).toBe(false);
  });

  it('marks Voice done and unlocks Review when every scene is voiced; Review is not done until every scene is marked', () => {
    const s = stepStates(detail({ scriptOk: true, scenes: ALL_VOICED }));
    expect(s.voice.done).toBe(true);
    expect(s.review).toEqual({ done: false, available: true });
  });

  it('keeps Voice done when a scene text changed (text_matches false is a note, never a lock)', () => {
    const s = stepStates(detail({ scriptOk: true, scenes: [scene(1, true, false), scene(2, true)] }));
    expect(s.voice.done).toBe(true);
    expect(s.review.available).toBe(true);
  });

  it('offers Pack exactly when can.pack says so', () => {
    expect(stepStates(detail({ scriptOk: true, scenes: ALL_VOICED, pack: false })).pack.available).toBe(false);
    expect(stepStates(detail({ scriptOk: true, scenes: ALL_VOICED, pack: true })).pack.available).toBe(true);
  });

  it('marks Pack done when a timeline or a manifest exists, and not offered when can.pack refuses', () => {
    const timeline = stepStates(detail({ scriptOk: true, scenes: ALL_VOICED, pack: true, files: { manifest: false, timeline: true } }));
    const manifest = stepStates(detail({ scriptOk: true, scenes: ALL_VOICED, pack: true, files: { manifest: true, timeline: false } }));
    const neither = stepStates(detail({ scriptOk: true, scenes: ALL_VOICED, pack: true }));
    expect(timeline.pack.done).toBe(true);
    expect(manifest.pack.done).toBe(true);
    expect(neither.pack.done).toBe(false);
    expect(stepStates(detail({ scriptOk: true, scenes: ALL_VOICED, pack: false, files: { manifest: true, timeline: true } })).pack.available).toBe(false);
  });

  it('never offers a step the server refuses, across every combination (P1)', () => {
    for (const scriptOk of [false, true]) {
      for (const scenes of [[], [scene(1, false)], [scene(1, true), scene(2, false)], ALL_VOICED]) {
        for (const pack of [false, true]) {
          const s = stepStates(detail({ scriptOk, scenes, pack }));
          expect(s.pack.available).toBe(pack);
          expect(s.review.available).toBe(s.voice.done);
          expect(s.review.done).toBe(false);
          if (!scriptOk) expect(s.voice.available).toBe(false);
        }
      }
    }
  });
});
