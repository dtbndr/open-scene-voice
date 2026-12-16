// Browser-side voice reference audio helpers: slug normalization, mono 16-bit PCM WAV encoding,
// chunked ASCII base64 encoding, and Web Audio decoding with upload vs auto-stop mic bounds.

export const VOICE_SLUG_RE = /^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$/;
export const MIN_VOICE_DURATION_S = 1.5;
export const MAX_VOICE_DURATION_S = 30.0;
export const TARGET_SAMPLE_RATE = 24000;
export const MAX_24K_FRAMES = 720000;
export const MAX_WAV_BYTES = 25 * 1024 * 1024;

export interface EncodedVoiceAudio {
  wavBytes: Uint8Array;
  wavBase64: string;
  blobUrl: string;
  durationS: number;
  sizeBytes: number;
}

export interface DecodeVoiceOptions {
  trimAutoStop?: boolean;
}

/** Normalize a display name to an ASCII slug matching `^[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?$` (or `''` if empty). */
export function slugifyVoiceName(name: string): string {
  return name
    .normalize('NFKD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 64)
    .replace(/-+$/, '');
}

function writeAscii(view: DataView, offset: number, text: string): void {
  for (let i = 0; i < text.length; i++) {
    view.setUint8(offset + i, text.charCodeAt(i));
  }
}

/** Encode mono Float32 PCM samples and sample rate into a RIFF/WAVE 16-bit PCM mono WAV Uint8Array. */
export function encodeMonoWav16(samples: Float32Array, sampleRate: number): Uint8Array {
  const rate = Math.round(sampleRate);
  if (!Number.isFinite(rate) || rate <= 0) {
    throw new Error('Sample rate must be a positive number.');
  }
  const dataSize = samples.length * 2;
  const buffer = new ArrayBuffer(44 + dataSize);
  const view = new DataView(buffer);

  writeAscii(view, 0, 'RIFF');
  view.setUint32(4, 36 + dataSize, true);
  writeAscii(view, 8, 'WAVE');
  writeAscii(view, 12, 'fmt ');
  view.setUint32(16, 16, true); // PCM fmt chunk length
  view.setUint16(20, 1, true); // PCM format
  view.setUint16(22, 1, true); // mono
  view.setUint32(24, rate, true);
  view.setUint32(28, rate * 2, true); // byte rate
  view.setUint16(32, 2, true); // block align
  view.setUint16(34, 16, true); // bits per sample
  writeAscii(view, 36, 'data');
  view.setUint32(40, dataSize, true);

  let offset = 44;
  for (let i = 0; i < samples.length; i++) {
    const raw = samples[i];
    const clamped = Number.isFinite(raw) ? Math.max(-1, Math.min(1, raw)) : 0;
    const pcm = clamped < 0 ? Math.round(clamped * 32768) : Math.round(clamped * 32767);
    view.setInt16(offset, Math.max(-32768, Math.min(32767, pcm)), true);
    offset += 2;
  }

  return new Uint8Array(buffer);
}

/** Convert a Uint8Array to ASCII base64 in 30 KiB chunks (multiple of 3) to avoid call-stack overflow. */
export function bytesToBase64(bytes: Uint8Array): string {
  const chunkSize = 30720; // 10240 * 3 -> no intermediate '=' padding
  const parts: string[] = [];
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const end = Math.min(i + chunkSize, bytes.length);
    let binary = '';
    for (let j = i; j < end; j++) {
      binary += String.fromCharCode(bytes[j]);
    }
    parts.push(btoa(binary));
  }
  return parts.join('');
}

function mixToMono(decoded: AudioBuffer): Float32Array {
  if (decoded.numberOfChannels <= 1) {
    return decoded.getChannelData(0);
  }
  const length = decoded.length;
  const channels = decoded.numberOfChannels;
  const mono = new Float32Array(length);
  for (let c = 0; c < channels; c++) {
    const data = decoded.getChannelData(c);
    for (let i = 0; i < length; i++) {
      mono[i] += data[i] / channels;
    }
  }
  return mono;
}

function getAudioContextConstructor(): typeof AudioContext {
  const ctor =
    globalThis.AudioContext ??
    (globalThis as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!ctor) {
    throw new Error('Web Audio decoding is not supported in this browser.');
  }
  return ctor;
}

/**
 * Decode a browser audio Blob via `AudioContext.decodeAudioData`, mix down to mono, enforce
 * duration (`1.5–30.0 s`) and 24 kHz resampled frame limits (`<= 720000`), and encode as 16-bit
 * PCM mono WAV (`<= 25 MiB`).
 *
 * Uploaded files (`trimAutoStop !== true`) over 30.0 s are rejected without silent truncation.
 * Auto-stopped mic recordings (`trimAutoStop: true`) are trimmed to fit `<= 720000` frames at 24 kHz.
 */
export async function decodeAndEncodeMonoWav16(
  blob: Blob,
  options?: DecodeVoiceOptions
): Promise<EncodedVoiceAudio> {
  const AudioCtx = getAudioContextConstructor();
  const arrayBuffer = await blob.arrayBuffer();
  const ctx = new AudioCtx();
  let decoded: AudioBuffer;
  try {
    decoded = await ctx.decodeAudioData(arrayBuffer);
  } finally {
    await ctx.close().catch(() => undefined);
  }

  const sampleRate = decoded.sampleRate;
  if (!Number.isFinite(sampleRate) || sampleRate <= 0 || decoded.length <= 0 || decoded.numberOfChannels <= 0) {
    throw new Error('Could not decode audio clip.');
  }

  let mono = mixToMono(decoded);
  const resampledFrames = (frames: number) => Math.ceil((frames * TARGET_SAMPLE_RATE) / sampleRate);

  if (options?.trimAutoStop === true) {
    if (resampledFrames(mono.length) > MAX_24K_FRAMES) {
      let maxFrames = Math.floor((MAX_24K_FRAMES * sampleRate) / TARGET_SAMPLE_RATE);
      while (maxFrames > 0 && resampledFrames(maxFrames) > MAX_24K_FRAMES) {
        maxFrames--;
      }
      mono = mono.subarray(0, maxFrames);
    }
  } else if (mono.length / sampleRate > MAX_VOICE_DURATION_S || resampledFrames(mono.length) > MAX_24K_FRAMES) {
    throw new Error('Audio clip must be 30.0 seconds or shorter.');
  }

  const durationS = mono.length / sampleRate;
  if (durationS < MIN_VOICE_DURATION_S) {
    throw new Error('Audio clip must be at least 1.5 seconds long.');
  }

  const wavBytes = encodeMonoWav16(mono, sampleRate);
  if (wavBytes.byteLength > MAX_WAV_BYTES) {
    throw new Error('Encoded WAV exceeds the 25 MiB limit.');
  }

  const wavBase64 = bytesToBase64(wavBytes);
  const blobUrl = URL.createObjectURL(new Blob([wavBytes.buffer as ArrayBuffer], { type: 'audio/wav' }));
  return {
    wavBytes,
    wavBase64,
    blobUrl,
    durationS,
    sizeBytes: wavBytes.byteLength
  };
}
