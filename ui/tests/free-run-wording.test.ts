// P1 rule "free routes show no quota or cost wording", judged by the run's own model (WS59 slice A). Pinned once, at the helper.
import { describe, expect, it } from 'vitest';
import type { Catalog } from '../src/lib/api/types';
import { PROGRESS_WORDS } from '../src/lib/voice/flow';
import { REVIEW_WORDS, runWords } from '../src/lib/voice/review';

const hosted = (id: string, models: string[]): Catalog['providers'][string] => ({ id, models, env_names: ['KEY'], voices: null, accepts_language: false, accepts_instruction: false, installed: null });
const local = (id: string, models: string[]): Catalog['providers'][string] => ({
  id,
  models,
  env_names: [],
  voices: null,
  accepts_language: false,
  accepts_instruction: false,
  installed: Object.fromEntries(models.map((model) => [model, true]))
});
const catalog: Catalog = {
  default_language: 'en-GB',
  providers: {
    vertex: hosted('vertex', ['gemini-3.8-flash-tts']),
    elevenlabs: hosted('elevenlabs', ['eleven_v4']),
    kokoro: local('kokoro', ['kokoro']),
    piper: local('piper', ['piper']),
    qwen: local('qwen', ['qwen3-tts-customvoice'])
  }
};

describe('free routes show no quota wording (P1, by the run model)', () => {
  it.each(['kokoro', 'piper', 'qwen3-tts-customvoice'])('local model %s: no quota text from any selector', (model) => {
    const words = runWords(catalog, model);
    expect(words.free).toBe(true);
    expect(words.cancelNote).toBeNull();
    expect(words.confirmQuota).toBeNull();
    expect(words.stopped).toBe('Stopped.');
    expect(`${words.cancelNote ?? ''}${words.confirmQuota ?? ''}${words.stopped}`).not.toMatch(/quota/i);
  });

  it.each(['gemini-3.8-flash-tts', 'eleven_v4', '', 'not-in-the-catalog', null, undefined])('hosted, empty or unknown model %s keeps the paid sentences byte for byte', (model) => {
    expect(runWords(catalog, model)).toEqual({
      free: false,
      cancelNote: PROGRESS_WORDS.cancelNote,
      confirmQuota: REVIEW_WORDS.confirmQuota,
      stopped: REVIEW_WORDS.stopped
    });
  });

  it('an unloaded catalog is not free', () => {
    expect(runWords(null, 'piper').free).toBe(false);
  });
});
