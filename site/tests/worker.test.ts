import { describe, expect, it, vi } from 'vitest';
import worker, { type Env } from '../worker/index';

function makeAssetsEnv(responseFactory?: (request: Request) => Response): {
  env: Env;
  fetchSpy: ReturnType<typeof vi.fn<(request: Request) => Promise<Response>>>;
} {
  const fetchSpy = vi.fn(async (request: Request) =>
    responseFactory ? responseFactory(request) : new Response(`asset:${new URL(request.url).pathname}`, { status: 200 })
  );
  return {
    env: { ASSETS: { fetch: fetchSpy } },
    fetchSpy
  };
}

describe('P0/P1 Cloudflare Worker routing rules', () => {
  it.each([
    'http://www.voiceyourscenes.com/some/path?a=1&b=2',
    'https://www.voiceyourscenes.com/some/path?a=1&b=2'
  ])(
    'P0: redirects %s in 1 hop (HTTP 301) to https://voiceyourscenes.com preserving path and query without calling ASSETS',
    async (inputUrl) => {
      const { env, fetchSpy } = makeAssetsEnv();
      const request = new Request(inputUrl);

      const response = await worker.fetch(request, env);

      expect(response.status).toBe(301);
      expect(response.headers.get('location')).toBe('https://voiceyourscenes.com/some/path?a=1&b=2');
      expect(fetchSpy).not.toHaveBeenCalled();
    }
  );

  it('P0: delegates apex https://voiceyourscenes.com/ to env.ASSETS.fetch(request) and returns its response', async () => {
    const expected = new Response('<html>apex</html>', {
      status: 200,
      headers: { 'content-type': 'text/html; charset=utf-8' }
    });
    const { env, fetchSpy } = makeAssetsEnv(() => expected);
    const request = new Request('https://voiceyourscenes.com/');

    const response = await worker.fetch(request, env);

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(fetchSpy).toHaveBeenCalledWith(request);
    expect(response).toBe(expected);
  });

  it.each(['/ops', '/api/intake', '/sample/'])(
    'P1: passes legacy path %s straight through to env.ASSETS.fetch(request) with no legacy route handlers',
    async (pathname) => {
      const expected = new Response('not found', { status: 404 });
      const { env, fetchSpy } = makeAssetsEnv(() => expected);
      const request = new Request(`https://voiceyourscenes.com${pathname}`);

      const response = await worker.fetch(request, env);

      expect(fetchSpy).toHaveBeenCalledTimes(1);
      expect(fetchSpy).toHaveBeenCalledWith(request);
      expect(response).toBe(expected);
    }
  );
});
