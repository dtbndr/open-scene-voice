// Empty Script screen 3-scene sample starter (WS74 Slice B).
// Every test names its P0/P1 rule per AGENTS.md.
import { afterEach, describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import ScriptEditor from '../src/lib/components/ScriptEditor.svelte';
import { SAMPLE_SCRIPT } from '../src/lib/script/sample';
import { ScriptModel } from '../src/lib/script/script.svelte';

function makeModel(id = 'demo'): ScriptModel {
  return new ScriptModel(id, {
    jobActive: () => false,
    reread: async () => {}
  });
}

function countMatches(html: string, needle: string): number {
  return html.split(needle).length - 1;
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('P1 SAMPLE_SCRIPT contract', () => {
  it('P1: SAMPLE_SCRIPT is LF-only, clean UTF-8, no [Pronunciations], 3 scenes, 400-600 spoken chars', () => {
    expect(SAMPLE_SCRIPT).not.toContain('[Pronunciations]');
    expect(SAMPLE_SCRIPT).not.toContain('\r');
    expect(SAMPLE_SCRIPT).not.toContain('\ufeff');
    expect(SAMPLE_SCRIPT).not.toContain('\t');
    // No disallowed ASCII control chars (anything 0x00-0x1F except LF, or 0x7F).
    expect(/[\x00-\x09\x0b-\x1f\x7f]/.test(SAMPLE_SCRIPT)).toBe(false);

    const lines = SAMPLE_SCRIPT.split('\n');
    expect(lines[0]).toMatch(/^# \S/);

    const headingIndices = lines
      .map((line, idx) => (line.startsWith('## ') ? idx : -1))
      .filter((idx) => idx !== -1);
    expect(headingIndices).toHaveLength(3);

    const bodies = headingIndices.map((start, i) => {
      const end = i + 1 < headingIndices.length ? headingIndices[i + 1] : lines.length;
      return lines.slice(start + 1, end).join('\n').trim();
    });
    for (const body of bodies) {
      expect(body.length).toBeGreaterThan(0);
    }

    const spokenChars = bodies.reduce((sum, body) => sum + body.length, 0);
    expect(spokenChars).toBeGreaterThanOrEqual(400);
    expect(spokenChars).toBeLessThanOrEqual(600);
  });
});

describe('P1 ScriptModel.loadSample behavior', () => {
  it('P1: loadSample fills empty editor, clears stale errors/notes, marks dirty, checks immediately, never saves, and no-ops when non-empty', async () => {
    vi.useFakeTimers();

    const seen: { method: string; url: string; body: string | undefined }[] = [];
    const fakeFetch = vi.fn(async (url: string, init: RequestInit = {}) => {
      seen.push({
        method: init.method ?? 'GET',
        url,
        body: typeof init.body === 'string' ? init.body : undefined
      });
      return {
        ok: true,
        status: 200,
        json: async () => ({ ok: true, scenes: 3, problems: [] })
      };
    });
    vi.stubGlobal('fetch', fakeFetch);

    const model = makeModel('demo');
    model.loaded = true;
    model.uploadError = 'Stale upload error';
    model.note = 'Stale line endings note';

    const sampleText = '# Sample\n\n## Scene 1: Hook\nFirst sentence. Second sentence.\n';
    model.loadSample(sampleText);

    expect(model.text).toBe(sampleText);
    expect(model.uploadError).toBeNull();
    expect(model.note).toBeNull();
    expect(model.dirty).toBe(true);

    // Check fires immediately without advancing timers past CHECK_DELAY_MS.
    const checkCalls = seen.filter((c) => c.method === 'POST' && c.url === '/api/projects/demo/check');
    expect(checkCalls).toHaveLength(1);
    expect(JSON.parse(checkCalls[0].body ?? '{}')).toEqual({ text: sampleText });

    // Never auto-saves (no PUT /api/projects/demo/script).
    const saveCalls = seen.filter((c) => c.method === 'PUT' && c.url === '/api/projects/demo/script');
    expect(saveCalls).toHaveLength(0);

    // Non-empty guard: calling loadSample again must be a no-op and never overwrite existing text.
    model.uploadError = 'Keep error on no-op';
    model.loadSample('## Scene 1: Overwrite\nShould not replace.\n');
    expect(model.text).toBe(sampleText);
    expect(model.uploadError).toBe('Keep error on no-op');
    expect(seen.filter((c) => c.method === 'POST' && c.url === '/api/projects/demo/check')).toHaveLength(1);
    expect(seen.filter((c) => c.method === 'PUT')).toHaveLength(0);

    model.dispose();
  });
});

describe('P1 ScriptEditor SSR sample starter button', () => {
  it('P1: shows tonal Load sample script button when empty and hides it when non-empty while keeping Save as sole primary', () => {
    const emptyModel = makeModel('demo');
    emptyModel.loaded = true;
    const emptyHtml = render(ScriptEditor, { props: { model: emptyModel } }).body;

    expect(emptyHtml).toMatch(/<button\b[^>]*preset-tonal[^>]*>Load sample script<\/button>/);
    expect(emptyHtml).not.toContain('preset-filled-primary-500');

    const filledModel = makeModel('demo');
    filledModel.loaded = true;
    filledModel.text = '## Scene 1: Hook\nHello world.\n';
    const filledHtml = render(ScriptEditor, { props: { model: filledModel } }).body;

    expect(filledHtml).not.toContain('Load sample script');
    expect(countMatches(filledHtml, 'preset-filled-primary-500')).toBe(1);
    expect(filledHtml).toMatch(/text-warning-950-50[^>]*>Changes not saved<\/span>/);
    expect(filledHtml).not.toMatch(/text-success-950-50[^>]*>Changes not saved<\/span>/);
  });
});
