// P1 & security tests for browser WAV decoding/encoding, VoiceRecorder, and Voices API client (WS79 Slice B).
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api, designPreviewAudioUrl, voiceAudioUrl } from '../src/lib/api/client';
import {
  MAX_WAV_BYTES,
  VOICE_SLUG_RE,
  bytesToBase64,
  decodeAndEncodeMonoWav16,
  encodeMonoWav16,
  slugifyVoiceName
} from '../src/lib/voices/audio';
import { VoiceRecorder } from '../src/lib/voices/recorder.svelte';

function makeFakeAudioBuffer(channels: Float32Array[], sampleRate: number): AudioBuffer {
  const length = channels[0]?.length ?? 0;
  return {
    sampleRate,
    length,
    duration: length / sampleRate,
    numberOfChannels: channels.length,
    getChannelData: (index: number) => channels[index]
  } as unknown as AudioBuffer;
}

function stubAudioContext(channels: Float32Array[], sampleRate: number) {
  const close = vi.fn(async () => undefined);
  const decodeAudioData = vi.fn(async () => makeFakeAudioBuffer(channels, sampleRate));
  const createAnalyser = vi.fn(() => ({
    fftSize: 256,
    frequencyBinCount: 128,
    getByteTimeDomainData: vi.fn((arr: Uint8Array) => {
      arr.fill(160);
    })
  }));
  const createMediaStreamSource = vi.fn(() => ({
    connect: vi.fn(),
    disconnect: vi.fn()
  }));

  class FakeAudioContext {
    close = close;
    decodeAudioData = decodeAudioData;
    createAnalyser = createAnalyser;
    createMediaStreamSource = createMediaStreamSource;
  }

  vi.stubGlobal('AudioContext', FakeAudioContext);
  return { close, decodeAudioData, createAnalyser, createMediaStreamSource };
}

function stubObjectUrls() {
  let seq = 0;
  const created: string[] = [];
  const revoked: string[] = [];
  const createSpy = vi.spyOn(URL, 'createObjectURL').mockImplementation(() => {
    const url = `blob:mock-${++seq}`;
    created.push(url);
    return url;
  });
  const revokeSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation((url: string) => {
    revoked.push(url);
  });
  return { created, revoked, createSpy, revokeSpy };
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('P1 slugifyVoiceName', () => {
  it('P1 normalizes display names to valid ASCII voice slugs matching backend grammar and returns empty for non-alphanumeric input', () => {
    const validCases: [string, string][] = [
      ['Warm Narrator!', 'warm-narrator'],
      ['  ___My_Voice 01  ', 'my-voice-01'],
      ['Café Éclair', 'cafe-eclair'],
      ['a', 'a'],
      [`${'a'.repeat(63)}-b`, 'a'.repeat(63)],
      ['A'.repeat(80), 'a'.repeat(64)]
    ];
    for (const [input, expected] of validCases) {
      const slug = slugifyVoiceName(input);
      expect(slug).toBe(expected);
      expect(VOICE_SLUG_RE.test(slug)).toBe(true);
    }
    expect(slugifyVoiceName('---!!!   ')).toBe('');
    expect(VOICE_SLUG_RE.test('voice_1')).toBe(false);
    expect(VOICE_SLUG_RE.test('voice-')).toBe(false);
  });
});

describe('P1 encodeMonoWav16 & bytesToBase64', () => {
  it('P1 writes valid 44-byte RIFF/WAVE mono 16-bit PCM header and clamped little-endian samples', () => {
    const samples = new Float32Array([-1.5, -1.0, 0.0, 0.5, 1.0, 1.5]);
    const wav = encodeMonoWav16(samples, 24000);
    expect(wav.byteLength).toBe(44 + samples.length * 2);

    const view = new DataView(wav.buffer, wav.byteOffset, wav.byteLength);
    const ascii = (start: number, len: number) =>
      String.fromCharCode(...wav.subarray(start, start + len));

    expect(ascii(0, 4)).toBe('RIFF');
    expect(view.getUint32(4, true)).toBe(36 + samples.length * 2);
    expect(ascii(8, 4)).toBe('WAVE');
    expect(ascii(12, 4)).toBe('fmt ');
    expect(view.getUint32(16, true)).toBe(16);
    expect(view.getUint16(20, true)).toBe(1); // PCM
    expect(view.getUint16(22, true)).toBe(1); // mono
    expect(view.getUint32(24, true)).toBe(24000);
    expect(view.getUint32(28, true)).toBe(48000);
    expect(view.getUint16(32, true)).toBe(2);
    expect(view.getUint16(34, true)).toBe(16);
    expect(ascii(36, 4)).toBe('data');
    expect(view.getUint32(40, true)).toBe(samples.length * 2);

    expect(view.getInt16(44, true)).toBe(-32768);
    expect(view.getInt16(46, true)).toBe(-32768);
    expect(view.getInt16(48, true)).toBe(0);
    expect(view.getInt16(50, true)).toBe(Math.round(0.5 * 32767));
    expect(view.getInt16(52, true)).toBe(32767);
    expect(view.getInt16(54, true)).toBe(32767);
  });

  it('P1 bytesToBase64 encodes non-3-aligned and large (>1 MiB) buffers without stack overflow', () => {
    const small = new Uint8Array([0, 1, 2, 253, 254, 255, 42]);
    expect(bytesToBase64(small)).toBe(Buffer.from(small).toString('base64'));

    const large = new Uint8Array(1_200_005);
    for (let i = 0; i < large.length; i += 4093) large[i] = i & 0xff;
    const encoded = bytesToBase64(large);
    expect(encoded.length).toBe(Math.ceil(large.length / 3) * 4);
    expect(Buffer.from(encoded, 'base64').equals(large)).toBe(true);
  });
});

describe('P1 decodeAndEncodeMonoWav16', () => {
  it('P1 mixes stereo to mono, closes AudioContext, and returns valid WAV metadata', async () => {
    const sampleRate = 24000;
    const frames = 48000; // 2.0 s
    const left = new Float32Array(frames).fill(0.5);
    const right = new Float32Array(frames).fill(-0.25);
    const ctx = stubAudioContext([left, right], sampleRate);
    const urls = stubObjectUrls();

    const result = await decodeAndEncodeMonoWav16(new Blob([new Uint8Array([1, 2, 3])]));

    expect(ctx.close).toHaveBeenCalledTimes(1);
    expect(result.durationS).toBeCloseTo(2.0, 5);
    expect(result.sizeBytes).toBe(44 + frames * 2);
    expect(result.wavBytes.byteLength).toBe(result.sizeBytes);
    expect(result.wavBase64).toBe(Buffer.from(result.wavBytes).toString('base64'));
    expect(result.blobUrl).toBe(urls.created[0]);

    const view = new DataView(result.wavBytes.buffer, result.wavBytes.byteOffset, result.wavBytes.byteLength);
    // Average of 0.5 and -0.25 is 0.125
    expect(view.getInt16(44, true)).toBe(Math.round(0.125 * 32767));
  });

  it('P1 rejects clips shorter than 1.5 s and closes AudioContext', async () => {
    const sampleRate = 24000;
    const ctx = stubAudioContext([new Float32Array(Math.floor(1.49 * sampleRate))], sampleRate);

    await expect(decodeAndEncodeMonoWav16(new Blob([new Uint8Array([1])]))).rejects.toThrow(/1\.5/);
    expect(ctx.close).toHaveBeenCalledTimes(1);
  });

  it('P1 rejects uploaded files over 30.0 s (or > 720000 frames at 24 kHz) without silent truncation', async () => {
    // 44100 Hz: 30.0 s is 1,323,000 frames; +1 frame pushes ceil(frames * 24000 / 44100) to 720001.
    const sampleRate = 44100;
    const ctx = stubAudioContext([new Float32Array(1_323_001)], sampleRate);

    await expect(decodeAndEncodeMonoWav16(new Blob([new Uint8Array([1])]))).rejects.toThrow(/30/);
    expect(ctx.close).toHaveBeenCalledTimes(1);
  });

  it('P1 trims auto-stopped mic recordings so ceil(frames * 24000 / sampleRate) <= 720000', async () => {
    const sampleRate = 48000;
    const rawFrames = Math.round(30.4 * sampleRate); // 30.4 s
    const ctx = stubAudioContext([new Float32Array(rawFrames)], sampleRate);
    stubObjectUrls();

    const result = await decodeAndEncodeMonoWav16(new Blob([new Uint8Array([1])]), { trimAutoStop: true });

    expect(ctx.close).toHaveBeenCalledTimes(1);
    const outFrames = (result.wavBytes.byteLength - 44) / 2;
    expect(Math.ceil((outFrames * 24000) / sampleRate)).toBeLessThanOrEqual(720000);
    expect(result.durationS).toBeLessThanOrEqual(30.0);
    expect(result.durationS).toBeGreaterThanOrEqual(29.99);
  });

  it('P1 rejects encoded WAV exceeding 25 MiB', async () => {
    // At 500 kHz for 26.5 s, PCM 16-bit is > 25 MiB while duration <= 30 s.
    const sampleRate = 500_000;
    const frames = Math.floor(MAX_WAV_BYTES / 2) + 100;
    const ctx = stubAudioContext([new Float32Array(frames)], sampleRate);

    await expect(decodeAndEncodeMonoWav16(new Blob([new Uint8Array([1])]))).rejects.toThrow(/25 MiB/);
    expect(ctx.close).toHaveBeenCalledTimes(1);
  });
});

describe('P1 VoiceRecorder', () => {
  function setupRecordingMocks(decodedFrames: number, sampleRate = 48000) {
    const trackStop = vi.fn();
    const fakeStream = {
      getTracks: () => [{ stop: trackStop }]
    } as unknown as MediaStream;

    const getUserMedia = vi.fn(async () => fakeStream);
    vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } });

    const instances: FakeMediaRecorder[] = [];
    class FakeMediaRecorder {
      static isTypeSupported = vi.fn((mime: string) => mime === 'audio/webm;codecs=opus');
      state: 'inactive' | 'recording' = 'inactive';
      mimeType: string;
      ondataavailable: ((ev: { data: Blob }) => void) | null = null;
      onstop: (() => void) | null = null;
      onerror: (() => void) | null = null;

      constructor(_stream: MediaStream, opts?: { mimeType?: string }) {
        this.mimeType = opts?.mimeType ?? 'audio/webm';
        instances.push(this);
      }
      start() {
        this.state = 'recording';
      }
      stop() {
        if (this.state !== 'recording') return;
        this.state = 'inactive';
        this.ondataavailable?.({ data: new Blob([new Uint8Array([1, 2, 3, 4])], { type: this.mimeType }) });
        this.onstop?.();
      }
    }
    vi.stubGlobal('MediaRecorder', FakeMediaRecorder);

    const ctx = stubAudioContext([new Float32Array(decodedFrames)], sampleRate);
    const urls = stubObjectUrls();

    return { trackStop, getUserMedia, instances, ctx, urls };
  }

  it('P1 auto-stops at 30 s with trimAutoStop: true, cleans up tracks & AudioContext, and revokes URL on dispose', async () => {
    vi.useFakeTimers();
    const sampleRate = 48000;
    const { trackStop, ctx, urls } = setupRecordingMocks(Math.round(30.3 * sampleRate), sampleRate);

    const recorder = new VoiceRecorder();
    expect(recorder.supported).toBe(true);

    await recorder.start();
    expect(recorder.state).toBe('recording');

    await vi.advanceTimersByTimeAsync(30_000);
    await vi.runAllTimersAsync();

    expect(recorder.state).toBe('ready');
    expect(recorder.autoStopped).toBe(true);
    expect(recorder.clip).not.toBeNull();
    expect(recorder.clip!.durationS).toBeLessThanOrEqual(30.0);
    expect(trackStop).toHaveBeenCalledTimes(1);
    // Once for live analyser context, once for decodeAudioData context.
    expect(ctx.close).toHaveBeenCalledTimes(2);

    const blobUrl = recorder.clip!.blobUrl;
    recorder.dispose();
    expect(urls.revoked).toContain(blobUrl);
  });

  it('P1 manual stop passes trimAutoStop: false (rejects >30 s) and cleans up resources', async () => {
    const sampleRate = 48000;
    const { trackStop, ctx } = setupRecordingMocks(Math.round(30.3 * sampleRate), sampleRate);

    const recorder = new VoiceRecorder();
    await recorder.start();
    recorder.stop();
    await Promise.resolve();
    await Promise.resolve();
    await new Promise((r) => setTimeout(r, 0));

    expect(recorder.state).toBe('error');
    expect(recorder.autoStopped).toBe(false);
    expect(recorder.error).toMatch(/30/);
    expect(trackStop).toHaveBeenCalledTimes(1);
    expect(ctx.close).toHaveBeenCalledTimes(2);
  });

  it('P1 cancel mid-recording stops tracks, closes AudioContext, and resets to idle without decoding', async () => {
    const { trackStop, ctx } = setupRecordingMocks(48000 * 3, 48000);

    const recorder = new VoiceRecorder();
    await recorder.start();
    recorder.cancel();

    expect(recorder.state).toBe('idle');
    expect(recorder.clip).toBeNull();
    expect(trackStop).toHaveBeenCalledTimes(1);
    expect(ctx.close).toHaveBeenCalledTimes(1);
    expect(ctx.decodeAudioData).not.toHaveBeenCalled();
  });

  it('P1 handles unsupported browser and denied mic permissions with inline error and no unhandled rejection', async () => {
    // 1. Missing mediaDevices / MediaRecorder
    vi.stubGlobal('navigator', {});
    vi.stubGlobal('MediaRecorder', undefined);
    const unsupported = new VoiceRecorder();
    expect(unsupported.supported).toBe(false);
    await unsupported.start();
    expect(unsupported.state).toBe('error');
    expect(unsupported.error).toMatch(/not supported/i);

    // 2. Denied permission
    const deniedErr = Object.assign(new Error('Permission denied'), { name: 'NotAllowedError' });
    vi.stubGlobal('navigator', {
      mediaDevices: { getUserMedia: vi.fn(async () => Promise.reject(deniedErr)) }
    });
    vi.stubGlobal('MediaRecorder', class {});
    const denied = new VoiceRecorder();
    await denied.start();
    expect(denied.state).toBe('error');
    expect(denied.error).toMatch(/permission|denied|microphone/i);
  });
});

describe('P1 & Security: Voices API client and URL helpers', () => {
  it('Security (read/write outside workspace): voiceAudioUrl and designPreviewAudioUrl validate strict ASCII patterns', () => {
    expect(voiceAudioUrl('warm-narrator-1')).toBe('/api/voices/warm-narrator-1/audio.wav');
    expect(voiceAudioUrl('a')).toBe('/api/voices/a/audio.wav');
    expect(() => voiceAudioUrl('voice_1')).toThrow();
    expect(() => voiceAudioUrl('voice-')).toThrow();
    expect(() => voiceAudioUrl('../etc')).toThrow();
    expect(() => voiceAudioUrl('BadUpper')).toThrow();

    const validId = '0123456789abcdef0123456789abcdef';
    expect(designPreviewAudioUrl(validId)).toBe(`/api/voices/design/previews/${validId}.wav`);
    expect(() => designPreviewAudioUrl('0123456789ABCDEF0123456789ABCDEF')).toThrow();
    expect(() => designPreviewAudioUrl('../outside')).toThrow();
  });

  it('P1 api.voices, addVoice, deleteVoice, and designVoice wire to /api/voices routes and reject bad delete slug', async () => {
    const calls: { url: string; method: string; body: string | undefined }[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init: RequestInit = {}) => {
        calls.push({ url, method: init.method ?? 'GET', body: init.body as string | undefined });
        return {
          ok: true,
          status: 200,
          json: async () => ({
            voices: [],
            design: { configured: true, url: 'http://127.0.0.1:8000', model: 'qwen-design', problem: null },
            deleted: 'narrator',
            ok: true
          })
        };
      })
    );

    const view = await api.voices();
    expect(view.design.configured).toBe(true);

    await api.addVoice({
      slug: 'narrator',
      name: 'Narrator',
      source: 'upload',
      wav_base64: 'UklGRg=='
    });
    await api.deleteVoice('narrator');
    await api.designVoice({ prompt: 'warm british voice' });

    expect(calls.map((c) => `${c.method} ${c.url}`)).toEqual([
      'GET /api/voices',
      'POST /api/voices',
      'DELETE /api/voices/narrator',
      'POST /api/voices/design'
    ]);
    expect(() => api.deleteVoice('../escape')).toThrow();
    expect(() => api.deleteVoice('voice_1')).toThrow();
    expect(() => api.deleteVoice('voice-')).toThrow();
  });
});
