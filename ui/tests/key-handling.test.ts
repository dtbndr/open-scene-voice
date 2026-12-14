// Key-handling table (U17). Every row is P0: a key value must leave the page only in its PUT body.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render } from 'svelte/server';
import { KEY_NAMES, type KeyName } from '../src/lib/api/types';
import MissingKeyPopup from '../src/lib/components/MissingKeyPopup.svelte';
import { afterPartialSave, KeysModel, SEND_ORDER } from '../src/lib/keys.svelte';

const SECRET = 'sk-test-SECRET-value-123';
const OTHER_SECRET = 'xi-test-OTHER-value-456';
const NAMES = ['ELEVENLABS_API_KEY', 'OPENROUTER_API_KEY'];

interface Seen {
  method: string;
  url: string;
  body: string | null;
}

/** A small stand-in for the key routes: PUT saves, GET and PUT answer the refreshed status. */
function fakeServer(options: { rejectName?: string; echoValue?: boolean } = {}) {
  const store = new Map<string, string>();
  const seen: Seen[] = [];
  const view = () => ({
    path: '/scratch/keys.env',
    keys: Object.fromEntries(NAMES.map((name) => [name, { saved: store.has(name) }])),
    ignored_environment: []
  });
  const reply = (status: number, body: unknown) => ({ ok: status < 400, status, json: async () => body });
  const fake = vi.fn(async (url: string, init: RequestInit = {}) => {
    const method = init.method ?? 'GET';
    const body = typeof init.body === 'string' ? init.body : null;
    seen.push({ method, url, body });
    const name = decodeURIComponent(url.replace('/api/keys/', ''));
    if (method === 'PUT') {
      const value = (JSON.parse(body ?? '{}') as { value: string }).value;
      if (name === options.rejectName) {
        const message = options.echoValue ? `The provider refused ${value}.` : 'The provider refused that value.';
        return reply(400, { error: { kind: 'bad_request', message } });
      }
      store.set(name, value);
    }
    return reply(200, view());
  });
  return { fake, seen, store };
}

function storageSpy() {
  return { getItem: vi.fn(), setItem: vi.fn(), removeItem: vi.fn(), clear: vi.fn(), key: vi.fn(), length: 0 };
}

let local: ReturnType<typeof storageSpy>;
let session: ReturnType<typeof storageSpy>;
let consoleSpies: ReturnType<typeof vi.spyOn>[];

beforeEach(() => {
  local = storageSpy();
  session = storageSpy();
  vi.stubGlobal('localStorage', local);
  vi.stubGlobal('sessionStorage', session);
  consoleSpies = (['log', 'info', 'warn', 'error', 'debug'] as const).map((level) => vi.spyOn(console, level).mockImplementation(() => {}));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

async function loaded(server: ReturnType<typeof fakeServer>) {
  vi.stubGlobal('fetch', server.fake);
  const model = new KeysModel();
  await model.load();
  return model;
}

describe('key handling', () => {
  it('P0: a good save clears each secret field and marks it saved', async () => {
    const model = await loaded(fakeServer());
    model.fields.ELEVENLABS_API_KEY.input = SECRET;
    model.fields.OPENROUTER_API_KEY.input = OTHER_SECRET;

    expect((await model.save(['ELEVENLABS_API_KEY'])).ok).toBe(true);
    expect((await model.save(['OPENROUTER_API_KEY'])).ok).toBe(true);

    expect(model.fields.ELEVENLABS_API_KEY.input).toBe('');
    expect(model.fields.OPENROUTER_API_KEY.input).toBe('');
    expect(model.fields.ELEVENLABS_API_KEY.saved).toBe(true);
    expect(model.fields.OPENROUTER_API_KEY.saved).toBe(true);
  });

  it('P0 key-leak: after a partial save a saved secret is cleared and never asked for or sent again (ElevenLabs saved, OpenRouter refused)', async () => {
    const server = fakeServer({ rejectName: 'OPENROUTER_API_KEY' });
    const model = await loaded(server);
    const asked: KeyName[] = ['ELEVENLABS_API_KEY', 'OPENROUTER_API_KEY'];
    model.fields.ELEVENLABS_API_KEY.input = SECRET;
    model.fields.OPENROUTER_API_KEY.input = OTHER_SECRET;

    const first = await model.save(asked);
    const rule = afterPartialSave(asked, first.saved);

    expect(first.ok).toBe(false);
    expect(rule.ask).toEqual(['OPENROUTER_API_KEY']);
    expect(rule.clear).toEqual(['ELEVENLABS_API_KEY']);
    expect(model.fields.ELEVENLABS_API_KEY.input).toBe('');

    await model.save(rule.ask);
    const sent = server.seen.filter((call) => call.method === 'PUT' && call.url === '/api/keys/ELEVENLABS_API_KEY');
    expect(sent).toHaveLength(1);
  });

  it('P0: a failed save keeps the typed value and the shown message does not contain it', async () => {
    const model = await loaded(fakeServer({ rejectName: 'ELEVENLABS_API_KEY', echoValue: true }));
    model.fields.ELEVENLABS_API_KEY.input = SECRET;

    const result = await model.save(['ELEVENLABS_API_KEY']);

    expect(result.ok).toBe(false);
    expect(model.fields.ELEVENLABS_API_KEY.input).toBe(SECRET);
    expect(model.error?.name).toBe('ELEVENLABS_API_KEY');
    expect(model.error?.message).not.toContain(SECRET);
    expect(model.error?.message.length).toBeGreaterThan(0);
  });

  // Security criterion "paid call without confirm". Characterization: the Keys dialog's one save path is KeysModel.save.
  it('paid call without confirm: saving keys (as the failure-view Keys dialog does) never posts a job', async () => {
    const server = fakeServer();
    const model = await loaded(server);
    model.fields.ELEVENLABS_API_KEY.input = SECRET;
    model.fields.OPENROUTER_API_KEY.input = OTHER_SECRET;

    await model.save(['ELEVENLABS_API_KEY']);
    await model.save(['OPENROUTER_API_KEY']);

    expect(server.seen.filter((call) => call.method === 'PUT')).toHaveLength(2);
    expect(server.seen.filter((call) => call.method === 'POST' || /\/api\/projects\/[^/]+\/jobs/.test(call.url))).toEqual([]);
  });

  it('P0: the value appears only in its PUT body, and nothing is written to storage or the console', async () => {
    const server = fakeServer();
    const model = await loaded(server);
    model.fields.ELEVENLABS_API_KEY.input = SECRET;
    model.fields.OPENROUTER_API_KEY.input = OTHER_SECRET;
    await model.save(['ELEVENLABS_API_KEY']);
    await model.save(['OPENROUTER_API_KEY']);
    await model.remove('OPENROUTER_API_KEY');

    for (const call of server.seen) {
      expect(call.url).not.toContain(SECRET);
      expect(call.url).not.toContain(OTHER_SECRET);
      const carries = (call.body ?? '').includes(SECRET) || (call.body ?? '').includes(OTHER_SECRET);
      expect(carries).toBe(call.method === 'PUT' && /ELEVENLABS_API_KEY|OPENROUTER_API_KEY/.test(call.url));
    }
    expect(server.seen.find((call) => call.method === 'DELETE')?.body).toBeNull();
    expect(server.seen.some((call) => call.url === '/api/keys/ELEVENLABS_API_KEY' && call.body === JSON.stringify({ value: SECRET }))).toBe(true);
    for (const spy of [...Object.values(local), ...Object.values(session)]) {
      if (typeof spy === 'function') expect(spy).not.toHaveBeenCalled();
    }
    for (const spy of consoleSpies) expect(spy).not.toHaveBeenCalled();
    expect(JSON.stringify(model.fields)).not.toContain(SECRET);
  });

  it('P0 key-leak: KEY_NAMES, SEND_ORDER, and KeysModel expose only ElevenLabs, OpenRouter, and Deepgram keys (no Google Cloud keys or region)', () => {
    const model = new KeysModel();
    expect(KEY_NAMES).toEqual(['ELEVENLABS_API_KEY', 'OPENROUTER_API_KEY', 'DEEPGRAM_API_KEY']);
    expect(SEND_ORDER).toEqual(['ELEVENLABS_API_KEY', 'OPENROUTER_API_KEY', 'DEEPGRAM_API_KEY']);
    expect(Object.keys(model.fields)).toEqual(['ELEVENLABS_API_KEY', 'OPENROUTER_API_KEY', 'DEEPGRAM_API_KEY']);
    expect('suggestedRegion' in model).toBe(false);
    expect('googleNames' in model).toBe(false);
  });

  it('P1 MissingKeyPopup renders ElevenLabs and OpenRouter titles and never a Google Cloud title', () => {
    const eleven = render(MissingKeyPopup, {
      props: { missing: ['ELEVENLABS_API_KEY'], onsaved: () => undefined, oncancel: () => undefined }
    }).body;
    expect(eleven).toContain('This needs your ElevenLabs key');

    const openrouter = render(MissingKeyPopup, {
      props: { missing: ['OPENROUTER_API_KEY'], onsaved: () => undefined, oncancel: () => undefined }
    }).body;
    expect(openrouter).toContain('This needs your OpenRouter key');

    const retired = render(MissingKeyPopup, {
      props: { missing: ['GOOGLE_CLOUD_PROJECT'] as never, onsaved: () => undefined, oncancel: () => undefined }
    }).body;
    expect(retired).not.toContain('Google Cloud');
  });
});
