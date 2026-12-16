// Chrome/Firefox MediaRecorder + AnalyserNode live meter + 30 s auto-stop voice recorder.
import { decodeAndEncodeMonoWav16, type EncodedVoiceAudio } from './audio';

export type RecorderState = 'idle' | 'requesting' | 'recording' | 'processing' | 'ready' | 'error';

const MAX_RECORDING_MS = 30_000;
const ELAPSED_TICK_MS = 100;
const PREFERRED_MIME_TYPES = [
  'audio/webm;codecs=opus',
  'audio/webm',
  'audio/ogg;codecs=opus',
  'audio/mp4'
];

function pickMimeType(): string {
  if (typeof MediaRecorder === 'undefined' || typeof MediaRecorder.isTypeSupported !== 'function') {
    return '';
  }
  for (const mime of PREFERRED_MIME_TYPES) {
    if (MediaRecorder.isTypeSupported(mime)) return mime;
  }
  return '';
}

function micErrorMessage(err: unknown): string {
  if (err && typeof err === 'object' && 'name' in err) {
    const name = String((err as { name?: unknown }).name);
    if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
      return 'Microphone permission was denied. Allow microphone access or upload an audio file instead.';
    }
    if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
      return 'No microphone was found on this device. Upload an audio file instead.';
    }
  }
  return err instanceof Error && err.message ? err.message : 'Could not access the microphone.';
}

export class VoiceRecorder {
  state = $state<RecorderState>('idle');
  level = $state(0);
  elapsedS = $state(0);
  error = $state<string | null>(null);
  clip = $state<EncodedVoiceAudio | null>(null);
  autoStopped = $state(false);

  #stream: MediaStream | null = null;
  #recorder: MediaRecorder | null = null;
  #audioCtx: AudioContext | null = null;
  #analyser: AnalyserNode | null = null;
  #meterData: Uint8Array<ArrayBuffer> | null = null;
  #chunks: Blob[] = [];
  #startedAt = 0;
  #elapsedTimer: ReturnType<typeof setInterval> | undefined;
  #autoStopTimer: ReturnType<typeof setTimeout> | undefined;
  #rafId: number | undefined;
  #session = 0;
  #pendingAutoStop = false;

  get supported(): boolean {
    return (
      typeof navigator !== 'undefined' &&
      typeof navigator.mediaDevices?.getUserMedia === 'function' &&
      typeof MediaRecorder !== 'undefined'
    );
  }

  async start(): Promise<void> {
    if (this.state === 'requesting' || this.state === 'recording' || this.state === 'processing') {
      return;
    }
    this.#revokeClip();
    this.error = null;
    this.autoStopped = false;
    this.elapsedS = 0;
    this.level = 0;

    if (!this.supported) {
      this.error = 'Microphone recording is not supported in this browser. Upload an audio file instead.';
      this.state = 'error';
      return;
    }

    const session = ++this.#session;
    this.state = 'requesting';

    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    } catch (err) {
      if (session !== this.#session) return;
      this.error = micErrorMessage(err);
      this.state = 'error';
      return;
    }

    if (session !== this.#session) {
      this.#stopTracks(stream);
      return;
    }

    this.#stream = stream;
    this.#chunks = [];
    this.#pendingAutoStop = false;
    this.#startMeter(stream);

    const mimeType = pickMimeType();
    let recorder: MediaRecorder;
    try {
      recorder = mimeType ? new MediaRecorder(stream, { mimeType }) : new MediaRecorder(stream);
    } catch (err) {
      this.#releaseCapture();
      this.error = err instanceof Error && err.message ? err.message : 'Could not start microphone recording.';
      this.state = 'error';
      return;
    }

    this.#recorder = recorder;
    recorder.ondataavailable = (ev: BlobEvent) => {
      if (ev.data && ev.data.size > 0) {
        this.#chunks.push(ev.data);
      }
    };
    recorder.onerror = () => {
      if (session !== this.#session) return;
      this.#releaseCapture();
      this.error = 'Microphone recording failed. Try again or upload an audio file.';
      this.state = 'error';
    };
    recorder.onstop = () => {
      const wasAutoStopped = this.#pendingAutoStop;
      const chunks = this.#chunks.slice();
      const recordedMime = recorder.mimeType || mimeType || 'audio/webm';
      this.#releaseCapture();
      if (session !== this.#session) return;
      void this.#finalize(session, chunks, recordedMime, wasAutoStopped);
    };

    this.#startedAt = Date.now();
    this.#elapsedTimer = setInterval(() => {
      if (session !== this.#session) return;
      this.elapsedS = Math.min(30, (Date.now() - this.#startedAt) / 1000);
    }, ELAPSED_TICK_MS);
    this.#autoStopTimer = setTimeout(() => {
      if (session !== this.#session) return;
      this.#finish(true);
    }, MAX_RECORDING_MS);

    recorder.start();
    this.state = 'recording';
  }

  stop(): void {
    this.#finish(false);
  }

  cancel(): void {
    this.#session++;
    this.#stopRecorderQuietly();
    this.#releaseCapture();
    this.#revokeClip();
    this.level = 0;
    this.elapsedS = 0;
    this.error = null;
    this.autoStopped = false;
    this.state = 'idle';
  }

  clearClip(): void {
    this.#revokeClip();
    this.autoStopped = false;
    this.elapsedS = 0;
    this.error = null;
    this.state = 'idle';
  }

  dispose(): void {
    this.#session++;
    this.#stopRecorderQuietly();
    this.#releaseCapture();
    this.#revokeClip();
    this.level = 0;
  }

  #finish(wasAutoStopped: boolean): void {
    if (this.state !== 'recording' || !this.#recorder) return;
    this.#pendingAutoStop = wasAutoStopped;
    this.#clearTimers();
    if (this.#recorder.state === 'recording') {
      this.#recorder.stop();
    }
  }

  async #finalize(session: number, chunks: Blob[], mimeType: string, wasAutoStopped: boolean): Promise<void> {
    this.state = 'processing';
    this.autoStopped = wasAutoStopped;
    this.level = 0;

    try {
      const blob = new Blob(chunks, { type: mimeType });
      const encoded = await decodeAndEncodeMonoWav16(blob, { trimAutoStop: wasAutoStopped });
      if (session !== this.#session) {
        URL.revokeObjectURL(encoded.blobUrl);
        return;
      }
      this.clip = encoded;
      this.elapsedS = encoded.durationS;
      this.state = 'ready';
    } catch (err) {
      if (session !== this.#session) return;
      this.error = err instanceof Error && err.message ? err.message : 'Could not process recording.';
      this.state = 'error';
    }
  }

  #startMeter(stream: MediaStream): void {
    const AudioCtx =
      globalThis.AudioContext ??
      (globalThis as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    try {
      const ctx = new AudioCtx();
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
      this.#audioCtx = ctx;
      this.#analyser = analyser;
      this.#meterData = new Uint8Array(new ArrayBuffer(analyser.frequencyBinCount));
      this.#tickMeter();
    } catch {
      // Live meter is optional; recording still proceeds.
    }
  }

  #tickMeter(): void {
    if (!this.#analyser || !this.#meterData) return;
    this.#analyser.getByteTimeDomainData(this.#meterData);
    let sumSq = 0;
    for (let i = 0; i < this.#meterData.length; i++) {
      const norm = (this.#meterData[i] - 128) / 128;
      sumSq += norm * norm;
    }
    this.level = Math.min(1, Math.sqrt(sumSq / this.#meterData.length) * 2.5);
    if (typeof requestAnimationFrame === 'function') {
      this.#rafId = requestAnimationFrame(() => this.#tickMeter());
    }
  }

  #stopRecorderQuietly(): void {
    if (this.#recorder) {
      this.#recorder.ondataavailable = null;
      this.#recorder.onstop = null;
      this.#recorder.onerror = null;
      if (this.#recorder.state === 'recording') {
        try {
          this.#recorder.stop();
        } catch {
          // Ignore stop errors during cancel/dispose.
        }
      }
      this.#recorder = null;
    }
  }

  #clearTimers(): void {
    if (this.#elapsedTimer !== undefined) {
      clearInterval(this.#elapsedTimer);
      this.#elapsedTimer = undefined;
    }
    if (this.#autoStopTimer !== undefined) {
      clearTimeout(this.#autoStopTimer);
      this.#autoStopTimer = undefined;
    }
    if (this.#rafId !== undefined && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(this.#rafId);
      this.#rafId = undefined;
    }
  }

  #stopTracks(stream: MediaStream | null): void {
    if (!stream) return;
    for (const track of stream.getTracks()) {
      track.stop();
    }
  }

  #releaseCapture(): void {
    this.#clearTimers();
    this.#stopTracks(this.#stream);
    this.#stream = null;
    this.#recorder = null;
    this.#chunks = [];
    this.#analyser = null;
    this.#meterData = null;
    if (this.#audioCtx) {
      const ctx = this.#audioCtx;
      this.#audioCtx = null;
      void ctx.close().catch(() => undefined);
    }
  }

  #revokeClip(): void {
    if (this.clip) {
      URL.revokeObjectURL(this.clip.blobUrl);
      this.clip = null;
    }
  }
}
