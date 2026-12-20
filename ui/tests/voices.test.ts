// Voices workspace controller, layout nav, and SSR contracts (WS79 slice C).
// Every test names its P0/P1 rule or named security criterion per AGENTS.md.
import { readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { createRawSnippet } from 'svelte';
import { render } from 'svelte/server';

vi.mock('$app/state', () => ({
  page: {
    url: new URL('http://127.0.0.1/voices'),
    params: {}
  }
}));

vi.mock('$app/navigation', () => ({
  goto: vi.fn()
}));

import { api, voiceAudioUrl } from '../src/lib/api/client';
import { ApiError } from '../src/lib/api/errors';
import type { KeysView, VoiceDesignResponse, VoiceRecord, VoicesView } from '../src/lib/api/types';
import { setPendingTryVoice, takePendingTryVoice } from '../src/lib/app.svelte';
import KeysDialog from '../src/lib/components/KeysDialog.svelte';
import KeysPanel from '../src/lib/components/KeysPanel.svelte';
import VoiceAddCard from '../src/lib/components/VoiceAddCard.svelte';
import VoiceDeleteDialog from '../src/lib/components/VoiceDeleteDialog.svelte';
import VoiceElevenLabsDialog from '../src/lib/components/VoiceElevenLabsDialog.svelte';
import VoicesPanel from '../src/lib/components/VoicesPanel.svelte';
import { KeysModel } from '../src/lib/keys.svelte';
import { Player, type AudioEventName, type AudioLike } from '../src/lib/player.svelte';
import { SHELL_WORDS } from '../src/lib/shell/words';
import type { EncodedVoiceAudio } from '../src/lib/voices/audio';
import {
  VOICE_DRAFT_ORDINAL,
  VOICE_LIBRARY_ORDINAL,
  VoicesController,
  hostedVoiceFailureView,
  takeSelectedFile,
  voiceElevenLabsState
} from '../src/lib/voices/controller.svelte';
import { VoiceRecorder } from '../src/lib/voices/recorder.svelte';
import Layout from '../src/routes/+layout.svelte';
import VoicesPage from '../src/routes/voices/+page.svelte';

class FakeAudio implements AudioLike {
  currentTime = 0;
  duration = 4.0;
  paused = true;
  readonly #handlers = new Map<AudioEventName, (() => void)[]>();
  constructor(readonly url: string) {}
  addEventListener(type: AudioEventName, listener: () => void): void {
    this.#handlers.set(type, [...(this.#handlers.get(type) ?? []), listener]);
  }
  emit(type: AudioEventName): void {
    for (const listener of this.#handlers.get(type) ?? []) listener();
  }
  play(): Promise<void> {
    this.paused = false;
    this.emit('play');
    return Promise.resolve();
  }
  pause(): void {
    if (!this.paused) {
      this.paused = true;
      this.emit('pause');
    }
  }
}

function fakePlayer(): { player: Player; created: FakeAudio[] } {
  const created: FakeAudio[] = [];
  const p = new Player((url) => {
    const audio = new FakeAudio(url);
    created.push(audio);
    return audio;
  });
  return { player: p, created };
}

function sampleVoice(slug: string, overrides: Partial<VoiceRecord> = {}): VoiceRecord {
  return {
    slug,
    name: overrides.name ?? slug[0].toUpperCase() + slug.slice(1),
    source: overrides.source ?? 'upload',
    created_at: '2026-12-16T12:00:00Z',
    duration_s: 5.2,
    sha256: 'a'.repeat(64),
    transcript: null,
    design_prompt: null,
    elevenlabs: null,
    ...overrides
  };
}

function sampleView(overrides: Partial<VoicesView> = {}): VoicesView {
  return {
    voices: [sampleVoice('alice'), sampleVoice('bob', { source: 'record' })],
    design: {
      configured: true,
      url: 'http://127.0.0.1:8000',
      model: 'qwen3-tts-voicedesign',
      problem: null
    },
    ...overrides
  };
}

function sampleClip(blobUrl = 'blob:voice-clip-1', wavBase64 = 'UklGRg=='): EncodedVoiceAudio {
  return {
    wavBytes: new Uint8Array([82, 73, 70, 70]),
    wavBase64,
    blobUrl,
    durationS: 4.5,
    sizeBytes: 44
  };
}

afterEach(() => {
  vi.restoreAllMocks();
  takePendingTryVoice();
});

describe('Voices nav link in app shell (WS79 C)', () => {
  it('P1: +layout.svelte renders Voices nav link to /voices between Projects and Try', () => {
    expect(SHELL_WORDS.voices).toBe('Voices');
    const { body } = render(Layout, { props: { children: createRawSnippet(() => ({ render: () => '' })) } });
    const projectsIdx = body.indexOf('href="/"');
    const voicesIdx = body.indexOf('href="/voices"');
    const tryIdx = body.indexOf('href="/try"');
    expect(voicesIdx).toBeGreaterThan(-1);
    expect(projectsIdx).toBeLessThan(voicesIdx);
    expect(voicesIdx).toBeLessThan(tryIdx);
    expect(body).toContain('>Voices<');
  });
});

describe('VoicesController state, payloads, playback, and teardown (WS79 C)', () => {
  it('P0: initial load fetches GET /api/voices and populates voices and non-network design status', async () => {
    const view = sampleView({
      design: { configured: false, url: null, model: null, problem: 'Set local-http URL in Local tools.' }
    });
    const spy = vi.spyOn(api, 'voices').mockResolvedValueOnce(view);
    const ctl = new VoicesController({ jobsBusy: () => false });

    await ctl.load();

    expect(spy).toHaveBeenCalledTimes(1);
    expect(ctl.loading).toBe(false);
    expect(ctl.voices.map((v) => v.slug)).toEqual(['alice', 'bob']);
    expect(ctl.design).toEqual(view.design);
  });

  it('P1: auto-slug derives from name until slug is manually edited and validates VOICE_SLUG_RE', () => {
    const ctl = new VoicesController({ jobsBusy: () => false });

    ctl.setName('Warm Narrator 01');
    expect(ctl.slug).toBe('warm-narrator-01');
    expect(ctl.slugValid).toBe(true);

    ctl.setSlug('custom-slug');
    ctl.setName('Different Name');
    expect(ctl.slug).toBe('custom-slug');
    expect(ctl.slugValid).toBe(true);

    ctl.setSlug('Invalid_Slug!');
    expect(ctl.slugValid).toBe(false);
    expect(ctl.slugError).not.toBeNull();
  });

  it('P0: upload, record, and design save payloads omit blank optional fields and refuse duplicate slugs without force', async () => {
    const revokeSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
    const addSpy = vi.spyOn(api, 'addVoice');
    const designSpy = vi.spyOn(api, 'designVoice');
    const recorder = new VoiceRecorder();
    const decode = vi.fn<() => Promise<EncodedVoiceAudio>>().mockResolvedValue(sampleClip('blob:upload-1', 'VVBMT0FE'));

    const ctl = new VoicesController({ recorder, jobsBusy: () => false, decode });

    // 1. Upload save
    const file = new File([new Uint8Array([1, 2, 3])], 'Warm Narrator.wav', { type: 'audio/wav' });
    await ctl.handleFile(file);
    expect(ctl.name).toBe('Warm Narrator');
    expect(ctl.slug).toBe('warm-narrator');

    const savedUpload = sampleVoice('warm-narrator', { name: 'Warm Narrator', source: 'upload' });
    addSpy.mockResolvedValueOnce({ voice: savedUpload });
    await ctl.saveVoice();

    expect(addSpy).toHaveBeenLastCalledWith({
      slug: 'warm-narrator',
      name: 'Warm Narrator',
      source: 'upload',
      wav_base64: 'VVBMT0FE',
      force: false
    });
    expect(revokeSpy).toHaveBeenCalledWith('blob:upload-1');
    expect(ctl.uploadClip).toBeNull();

    // 2. Record save with transcript
    ctl.setMode('record');
    recorder.clip = sampleClip('blob:rec-1', 'UkVDT1JE');
    ctl.setName('Studio Mic');
    ctl.setTranscript('  Hello world.  ');
    const savedRecord = sampleVoice('studio-mic', { name: 'Studio Mic', source: 'record', transcript: 'Hello world.' });
    addSpy.mockResolvedValueOnce({ voice: savedRecord });
    await ctl.saveVoice();

    expect(addSpy).toHaveBeenLastCalledWith({
      slug: 'studio-mic',
      name: 'Studio Mic',
      source: 'record',
      wav_base64: 'UkVDT1JE',
      transcript: 'Hello world.',
      force: false
    });

    // 3. Design generate omits blank optional text/model, and design save sends preview_id (omitting blank transcript)
    ctl.design = { configured: true, url: 'http://127.0.0.1:8000', model: 'qwen3-tts-voicedesign', problem: null };
    ctl.setMode('design');
    ctl.designPrompt = '  Crisp British documentary voice  ';
    ctl.designText = '   ';
    ctl.designModel = '   ';

    const preview: VoiceDesignResponse = {
      ok: true,
      provider: 'local-http',
      id: 'preview1234',
      audio_url: '/api/voices/design/previews/preview1234.wav',
      duration_s: 3.4,
      sha256: 'b'.repeat(64),
      transcript: 'Default preview line.',
      design_prompt: 'Crisp British documentary voice',
      previews: [
        {
          id: 'preview1234',
          index: 1,
          audio_url: '/api/voices/design/previews/preview1234.wav',
          duration_s: 3.4,
          sha256: 'b'.repeat(64)
        }
      ]
    };
    designSpy.mockResolvedValueOnce(preview);
    await ctl.generateDesign();

    expect(designSpy).toHaveBeenCalledWith({ prompt: 'Crisp British documentary voice' });
    expect(ctl.designPreview).toEqual(preview.previews[0]);

    ctl.setName('Doc Voice');
    const savedDesign = sampleVoice('doc-voice', { name: 'Doc Voice', source: 'design' });
    addSpy.mockResolvedValueOnce({ voice: savedDesign });
    await ctl.saveVoice();

    expect(addSpy).toHaveBeenLastCalledWith({
      slug: 'doc-voice',
      name: 'Doc Voice',
      source: 'design',
      preview_id: 'preview1234',
      force: false
    });

    // 4. Duplicate slug 409 surfaces inline without force overwrite
    ctl.setMode('record');
    recorder.clip = sampleClip('blob:rec-dup', 'RFVQ');
    ctl.setName('Doc Voice');
    addSpy.mockRejectedValueOnce(new ApiError(409, 'not_allowed', 'Voice "doc-voice" already exists.'));
    await ctl.saveVoice();
    expect(ctl.saveError).toBe('Voice "doc-voice" already exists.');
    expect(addSpy).toHaveBeenLastCalledWith(expect.objectContaining({ force: false }));
  });

  it('P0: activeAudioKey gates player.toggle vs player.start when switching library voices or draft clips', () => {
    const { player } = fakePlayer();
    const startSpy = vi.spyOn(player, 'start');
    const toggleSpy = vi.spyOn(player, 'toggle');
    const ctl = new VoicesController({ player, jobsBusy: () => false });

    // Start alice -> player.start(-2, /api/voices/alice/audio.wav)
    ctl.toggleVoicePlayback('alice');
    expect(startSpy).toHaveBeenCalledTimes(1);
    expect(startSpy).toHaveBeenLastCalledWith(VOICE_LIBRARY_ORDINAL, voiceAudioUrl('alice'), expect.any(Object));
    expect(ctl.activeAudioKey).toBe('voice:alice');
    expect(ctl.isVoicePlaying('alice')).toBe(true);

    // Same voice again -> player.toggle(-2, /api/voices/alice/audio.wav)
    ctl.toggleVoicePlayback('alice');
    expect(toggleSpy).toHaveBeenCalledTimes(1);
    expect(toggleSpy).toHaveBeenLastCalledWith(VOICE_LIBRARY_ORDINAL, voiceAudioUrl('alice'), expect.any(Object));

    // Switch to bob -> MUST call player.start(-2, /api/voices/bob/audio.wav), NOT toggle
    ctl.toggleVoicePlayback('bob');
    expect(startSpy).toHaveBeenCalledTimes(2);
    expect(startSpy).toHaveBeenLastCalledWith(VOICE_LIBRARY_ORDINAL, voiceAudioUrl('bob'), expect.any(Object));
    expect(toggleSpy).toHaveBeenCalledTimes(1);
    expect(ctl.activeAudioKey).toBe('voice:bob');
    expect(ctl.isVoicePlaying('bob')).toBe(true);
    expect(ctl.isVoicePlaying('alice')).toBe(false);

    // Switch to draft clip -> player.start(-1, blob:draft-1)
    ctl.toggleDraftPlayback('blob:draft-1');
    expect(startSpy).toHaveBeenCalledTimes(3);
    expect(startSpy).toHaveBeenLastCalledWith(VOICE_DRAFT_ORDINAL, 'blob:draft-1', expect.any(Object));
    expect(ctl.activeAudioKey).toBe('draft:blob:draft-1');

    // Switch to a different draft clip -> player.start(-1, blob:draft-2)
    ctl.toggleDraftPlayback('blob:draft-2');
    expect(startSpy).toHaveBeenCalledTimes(4);
    expect(startSpy).toHaveBeenLastCalledWith(VOICE_DRAFT_ORDINAL, 'blob:draft-2', expect.any(Object));
    expect(ctl.activeAudioKey).toBe('draft:blob:draft-2');
  });

  it('P0: unmount revokes uploaded blobUrl, disposes recorder, clears activeAudioKey, and stops only /voices ordinals (-1/-2)', async () => {
    const revokeSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
    vi.spyOn(api, 'voices').mockResolvedValue(sampleView());

    // Case 1: /voices owns playback (ordinal -2) -> stopped on unmount
    const { player: p1 } = fakePlayer();
    const stopSpy1 = vi.spyOn(p1, 'stop');
    const rec1 = new VoiceRecorder();
    const disposeSpy1 = vi.spyOn(rec1, 'dispose');
    const decode1 = vi.fn<() => Promise<EncodedVoiceAudio>>().mockResolvedValue(sampleClip('blob:unmount-1'));
    const ctl1 = new VoicesController({ player: p1, recorder: rec1, jobsBusy: () => false, decode: decode1 });

    const unmount1 = ctl1.mount();
    await ctl1.handleFile(new File([new Uint8Array([1])], 'clip.wav', { type: 'audio/wav' }));
    ctl1.toggleVoicePlayback('alice');
    expect(p1.ordinal).toBe(VOICE_LIBRARY_ORDINAL);

    unmount1();
    expect(revokeSpy).toHaveBeenCalledWith('blob:unmount-1');
    expect(disposeSpy1).toHaveBeenCalledTimes(1);
    expect(stopSpy1).toHaveBeenCalled();
    expect(p1.ordinal).toBeNull();
    expect(ctl1.activeAudioKey).toBeNull();

    // Case 2: unrelated playback (ordinal 1, e.g. Review scene) -> MUST NOT stop on unmount
    const { player: p2 } = fakePlayer();
    p2.start(1, '/api/projects/demo/audio/001.wav');
    const stopSpy2 = vi.spyOn(p2, 'stop');
    const ctl2 = new VoicesController({ player: p2, jobsBusy: () => false });
    const unmount2 = ctl2.mount();
    unmount2();

    expect(stopSpy2).not.toHaveBeenCalled();
    expect(p2.ordinal).toBe(1);
  });

  it('P0: delete confirmation removes voice, stops playback if currently playing, and surfaces 409 busy', async () => {
    const { player } = fakePlayer();
    const stopSpy = vi.spyOn(player, 'stop');
    const deleteSpy = vi.spyOn(api, 'deleteVoice');
    const ctl = new VoicesController({ player, jobsBusy: () => false });
    ctl.voices = [sampleVoice('alice'), sampleVoice('bob')];

    // Play alice, then delete alice -> stops playback + clears activeAudioKey
    ctl.toggleVoicePlayback('alice');
    expect(ctl.activeAudioKey).toBe('voice:alice');
    ctl.requestDelete(ctl.voices[0]);
    expect(ctl.deleteTarget?.slug).toBe('alice');

    deleteSpy.mockResolvedValueOnce({ deleted: 'alice' });
    await ctl.confirmDelete();

    expect(deleteSpy).toHaveBeenCalledWith('alice');
    expect(stopSpy).toHaveBeenCalled();
    expect(ctl.activeAudioKey).toBeNull();
    expect(ctl.deleteTarget).toBeNull();
    expect(ctl.voices.map((v) => v.slug)).toEqual(['bob']);

    // 409 busy error stays surfaced in dialog without removing voice
    ctl.requestDelete(ctl.voices[0]);
    deleteSpy.mockRejectedValueOnce(new ApiError(409, 'busy', 'A voicing job is running.'));
    await ctl.confirmDelete();
    expect(ctl.deleteError).toBe('A voicing job is running.');
    expect(ctl.voices.map((v) => v.slug)).toEqual(['bob']);
  });

  it('P1: Try handoff sets in-memory pendingTryVoice before navigation and takePendingTryVoice clears after one read', () => {
    const events: string[] = [];
    const ctl = new VoicesController({
      jobsBusy: () => false,
      navigate: (path) => {
        events.push(`navigate:${path}`);
        events.push(`pending:${takePendingTryVoice()}`);
      }
    });

    ctl.tryVoice('alice');
    expect(events).toEqual(['navigate:/try', 'pending:alice']);
    expect(takePendingTryVoice()).toBeNull();

    setPendingTryVoice('bob');
    expect(takePendingTryVoice()).toBe('bob');
    expect(takePendingTryVoice()).toBeNull();
  });

  it('P1: concurrent confirmDelete does not wedge generateDesign busy flag, and clearUpload cancels an in-flight handleFile decode', async () => {
    const revokeSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => undefined);
    let resolveDesign!: (value: VoiceDesignResponse) => void;
    vi.spyOn(api, 'designVoice').mockImplementationOnce(
      () => new Promise<VoiceDesignResponse>((resolve) => { resolveDesign = resolve; })
    );
    vi.spyOn(api, 'deleteVoice').mockResolvedValueOnce({ deleted: 'alice' });

    let resolveDecode!: (value: EncodedVoiceAudio) => void;
    const decode = vi.fn<() => Promise<EncodedVoiceAudio>>().mockImplementationOnce(
      () => new Promise<EncodedVoiceAudio>((resolve) => { resolveDecode = resolve; })
    );

    const ctl = new VoicesController({ jobsBusy: () => false, decode });
    ctl.voices = [sampleVoice('alice')];
    ctl.design = { configured: true, url: 'http://127.0.0.1:8000', model: 'qwen3-tts-voicedesign', problem: null };

    // 1. Start generateDesign, then confirmDelete while design is still in flight
    ctl.setMode('design');
    ctl.designPrompt = 'Calm studio voice';
    const designPromise = ctl.generateDesign();
    expect(ctl.designing).toBe(true);

    ctl.requestDelete(ctl.voices[0]);
    await ctl.confirmDelete();
    expect(ctl.deleting).toBe(false);
    expect(ctl.voices).toEqual([]);

    resolveDesign({
      ok: true,
      provider: 'local-http',
      id: 'preview999',
      audio_url: '/api/voices/design/previews/preview999.wav',
      duration_s: 3.1,
      sha256: 'c'.repeat(64),
      transcript: 'Hello.',
      design_prompt: 'Calm studio voice',
      previews: [
        {
          id: 'preview999',
          index: 1,
          audio_url: '/api/voices/design/previews/preview999.wav',
          duration_s: 3.1,
          sha256: 'c'.repeat(64)
        }
      ]
    });
    await designPromise;

    expect(ctl.designing).toBe(false);
    expect(ctl.designPreview?.id).toBe('preview999');
    ctl.setName('Calm Studio');
    expect(ctl.canSave).toBe(true);

    // 2. Start handleFile, then clearUpload before decode resolves -> late decode revoked & ignored
    ctl.setMode('upload');
    ctl.name = '';
    ctl.slug = '';
    const file = new File([new Uint8Array([1, 2, 3])], 'Late Clip.wav', { type: 'audio/wav' });
    const decodePromise = ctl.handleFile(file);
    expect(ctl.uploading).toBe(true);

    ctl.clearUpload();
    expect(ctl.uploading).toBe(false);

    resolveDecode(sampleClip('blob:late-decode'));
    await decodePromise;

    expect(revokeSpy).toHaveBeenCalledWith('blob:late-decode');
    expect(ctl.uploadClip).toBeNull();
    expect(ctl.uploading).toBe(false);
    expect(ctl.name).toBe('');
    expect(ctl.slug).toBe('');
  });

  it('P1: takeSelectedFile captures the file and clears input.value so re-selecting the same path fires onchange', () => {
    const file = new File([new Uint8Array([1, 2, 3])], 'sample.wav', { type: 'audio/wav' });
    const fakeInput = { files: [file], value: 'C:\\fakepath\\sample.wav' };

    const picked = takeSelectedFile(fakeInput);
    expect(picked).toBe(file);
    expect(fakeInput.value).toBe('');
  });

  it('P1: generateDesign collapses line breaks and tabs to single spaces on prompt, text, and model', async () => {
    const designSpy = vi.spyOn(api, 'designVoice').mockResolvedValueOnce({
      ok: true,
      provider: 'local-http',
      id: 'preview-ws',
      audio_url: '/api/voices/design/previews/preview-ws.wav',
      duration_s: 2.5,
      sha256: 'd'.repeat(64),
      transcript: 'Hello world.',
      design_prompt: 'Warm narrator slow cadence steady tone',
      previews: [
        {
          id: 'preview-ws',
          index: 1,
          audio_url: '/api/voices/design/previews/preview-ws.wav',
          duration_s: 2.5,
          sha256: 'd'.repeat(64)
        }
      ]
    });
    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.design = { configured: true, url: 'http://127.0.0.1:8000', model: 'qwen3-tts-voicedesign', problem: null };
    ctl.setMode('design');
    ctl.designPrompt = '  Warm narrator\nslow\r\ncadence\t\tsteady tone  ';
    ctl.designText = 'Line one\r\nLine two\tline three';
    ctl.designModel = '  qwen3-tts\n\tvoicedesign  ';

    await ctl.generateDesign();

    expect(designSpy).toHaveBeenCalledWith({
      prompt: 'Warm narrator slow cadence steady tone',
      text: 'Line one Line two line three',
      model: 'qwen3-tts voicedesign'
    });
  });
});

describe('Voices SSR render without button hydration comments (WS79 C)', () => {
  it('P1: VoicesPage, VoicesPanel, and VoiceDeleteDialog render cleanly via SSR with no comment nodes inside <button>', async () => {
    const pageHtml = render(VoicesPage).body;
    expect(pageHtml).toContain('>Voices<');

    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.loading = false;
    ctl.voices = [sampleVoice('alice', { transcript: 'Sample reference line.' })];
    ctl.design = { configured: true, url: 'http://127.0.0.1:8000', model: 'qwen3-tts-voicedesign', problem: null };

    const panelHtml = render(VoicesPanel, { props: { ctl } }).body;
    expect(panelHtml).toContain('Upload audio');
    expect(panelHtml).toContain('Record mic');
    expect(panelHtml).toContain('Design voice');
    expect(panelHtml).toContain('alice');
    expect(panelHtml).toContain('Save voice');

    const dialogHtml = render(VoiceDeleteDialog, {
      props: {
        voice: ctl.voices[0],
        deleting: false,
        error: null,
        onconfirm: () => undefined,
        oncancel: () => undefined
      }
    }).body;
    expect(dialogHtml).toContain('alice');

    // Verify no Svelte {#if} block markers (`<!--[-->`) appear directly inside <button>...</button> (outside Lucide <svg>)
    for (const html of [pageHtml, panelHtml, dialogHtml]) {
      const buttons = html.match(/<button\b[\s\S]*?<\/button>/g) ?? [];
      expect(buttons.length).toBeGreaterThan(0);
      for (const btn of buttons) {
        const withoutSvg = btn.replace(/<svg\b[\s\S]*?<\/svg>/g, '');
        expect(withoutSvg).not.toContain('<!--[');
      }
    }
  });
});

function sampleKeysView(elevenlabsSaved: boolean): KeysView {
  return {
    path: '/tmp/keys.env',
    keys: {
      ELEVENLABS_API_KEY: { saved: elevenlabsSaved },
      OPENROUTER_API_KEY: { saved: false },
      DEEPGRAM_API_KEY: { saved: false }
    },
    ignored_environment: []
  };
}

function sampleElevenLabsBatch(): Extract<VoiceDesignResponse, { ok: true; provider: 'elevenlabs' }> {
  return {
    ok: true,
    provider: 'elevenlabs',
    transcript: 'Generated ElevenLabs sample transcript over one hundred characters long for previewing the designed voice cleanly.',
    design_prompt: 'Warm British documentary narrator with calm pacing',
    previews: [
      {
        id: '11111111111111111111111111111111',
        index: 1,
        audio_url: '/api/voices/design/previews/11111111111111111111111111111111.wav',
        duration_s: 6.1,
        sha256: '1'.repeat(64)
      },
      {
        id: '22222222222222222222222222222222',
        index: 2,
        audio_url: '/api/voices/design/previews/22222222222222222222222222222222.wav',
        duration_s: 5.8,
        sha256: '2'.repeat(64)
      }
    ]
  };
}

describe('Keys scope hints for ElevenLabs (WS82 C1)', () => {
  it('P1: KeysPanel and KeysDialog display required ElevenLabs scoped-key permissions (text_to_speech, voice_generation, voices_write)', () => {
    const model = new KeysModel();
    model.loaded = true;
    const panelHtml = render(KeysPanel, {
      props: { model, showContinue: false, anyDraft: false }
    }).body;
    for (const scope of ['text_to_speech', 'voice_generation', 'voices_write']) {
      expect(panelHtml).toContain(scope);
    }

    const dialogHtml = render(KeysDialog, {
      props: { open: true, provider: 'elevenlabs' }
    }).body;
    expect(dialogHtml).toContain('Keys');

    const uiSrc = resolve(dirname(fileURLToPath(import.meta.url)), '../src');
    const dialogSource = readFileSync(resolve(uiSrc, 'lib/components/KeysDialog.svelte'), 'utf8');
    expect(dialogSource).toContain('ELEVENLABS_KEY_SCOPE_NOTE');
    expect(dialogSource).toContain('name="ELEVENLABS_API_KEY"');
  });
});

describe('Hosted ElevenLabs Voice Design flow (WS82 C1)', () => {
  it('P0 [security: paid call without confirm]: ElevenLabs mode validates normalized lengths, checks key, transitions MissingKeyPopup to confirm dialog without auto-post, and posts exact confirm', async () => {
    const keysSpy = vi.spyOn(api, 'keys');
    const designSpy = vi.spyOn(api, 'designVoice');
    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.design = { configured: false, url: null, model: null, problem: 'No local-http server.' };
    ctl.setMode('design');
    ctl.setDesignProvider('elevenlabs');

    // Local-http unconfigured must NOT block ElevenLabs mode once prompt is >= 20 normalized chars
    ctl.designPrompt = 'Too short';
    expect(ctl.canDesign).toBe(false);
    expect(ctl.designPromptError).not.toBeNull();

    ctl.designPrompt = '  Warm British\ndocumentary\t\tnarrator with calm pacing  ';
    ctl.designText = 'Short text';
    expect(ctl.canDesign).toBe(false);
    expect(ctl.designTextError).not.toBeNull();

    ctl.designText = '   ';
    ctl.designModel = '   ';
    expect(ctl.canDesign).toBe(true);
    expect(ctl.designPromptError).toBeNull();
    expect(ctl.designTextError).toBeNull();

    // Missing key -> opens MissingKeyPopup, does NOT post
    keysSpy.mockResolvedValueOnce(sampleKeysView(false));
    await ctl.generateDesign();
    expect(ctl.popupMissing).toEqual(['ELEVENLABS_API_KEY']);
    expect(ctl.designConfirm).toBeNull();
    expect(designSpy).not.toHaveBeenCalled();

    // Saving key via MissingKeyPopup transitions directly to confirmation dialog, NEVER auto-posts
    ctl.afterKeyPopup();
    expect(ctl.popupMissing).toEqual([]);
    expect(ctl.designConfirm).toEqual({
      prompt: 'Warm British documentary narrator with calm pacing',
      text: null,
      model: null
    });
    expect(designSpy).not.toHaveBeenCalled();

    // Positive control: explicit confirm posts exact body (blank text/model omitted top-level, null in confirm)
    designSpy.mockResolvedValueOnce(sampleElevenLabsBatch());
    await ctl.confirmDesign();
    expect(designSpy).toHaveBeenCalledTimes(1);
    expect(designSpy).toHaveBeenLastCalledWith({
      provider: 'elevenlabs',
      prompt: 'Warm British documentary narrator with calm pacing',
      confirm: {
        provider: 'elevenlabs',
        prompt: 'Warm British documentary narrator with calm pacing',
        text: null,
        model: null
      }
    });
  });

  it('P0: multi-preview picker defaults to Preview 1, switches selection, plays per preview via shared player + VOICE_DRAFT_ORDINAL, and displays resolved transcript', async () => {
    const { player } = fakePlayer();
    const startSpy = vi.spyOn(player, 'start');
    vi.spyOn(api, 'keys').mockResolvedValueOnce(sampleKeysView(true));
    vi.spyOn(api, 'designVoice').mockResolvedValueOnce(sampleElevenLabsBatch());

    const ctl = new VoicesController({ player, jobsBusy: () => false });
    ctl.loading = false;
    ctl.setMode('design');
    ctl.setDesignProvider('elevenlabs');
    ctl.designPrompt = 'Warm British documentary narrator with calm pacing';

    await ctl.generateDesign();
    expect(ctl.designConfirm).not.toBeNull();
    await ctl.confirmDesign();

    expect(ctl.designBatch?.previews).toHaveLength(2);
    expect(ctl.selectedPreviewId).toBe('11111111111111111111111111111111');
    expect(ctl.designPreview?.index).toBe(1);

    ctl.toggleDraftPlayback('/api/voices/design/previews/11111111111111111111111111111111.wav');
    expect(startSpy).toHaveBeenLastCalledWith(
      VOICE_DRAFT_ORDINAL,
      '/api/voices/design/previews/11111111111111111111111111111111.wav',
      expect.any(Object)
    );
    expect(ctl.isPreviewPlaying('/api/voices/design/previews/11111111111111111111111111111111.wav')).toBe(true);
    expect(ctl.isPreviewPlaying('/api/voices/design/previews/22222222222222222222222222222222.wav')).toBe(false);

    ctl.selectPreview('22222222222222222222222222222222');
    expect(ctl.selectedPreviewId).toBe('22222222222222222222222222222222');
    expect(ctl.designPreview?.index).toBe(2);

    const html = render(VoicesPanel, { props: { ctl } }).body;
    expect(html).toContain('Preview 1');
    expect(html).toContain('Preview 2');
    expect(html).toContain('Generated ElevenLabs sample transcript');
  });

  it('P0 [security: paid call without confirm]: remote save defaults unchecked, resets on new batch/provider switch, keeps offline POST /api/voices when unchecked, and gates POST /api/voices/design/save-remote without transcript when checked', async () => {
    const keysSpy = vi.spyOn(api, 'keys');
    const addSpy = vi.spyOn(api, 'addVoice');
    const saveRemoteSpy = vi.spyOn(api, 'saveRemoteDesign');
    const designSpy = vi.spyOn(api, 'designVoice');

    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.loading = false;
    ctl.setMode('design');
    ctl.setDesignProvider('elevenlabs');
    ctl.designPrompt = 'Warm British documentary narrator with calm pacing';

    // Generate batch -> saveRemote defaults false
    keysSpy.mockResolvedValueOnce(sampleKeysView(true));
    designSpy.mockResolvedValueOnce(sampleElevenLabsBatch());
    await ctl.generateDesign();
    await ctl.confirmDesign();
    expect(ctl.saveRemote).toBe(false);

    // Provider switch resets saveRemote
    ctl.setSaveRemote(true);
    expect(ctl.saveRemote).toBe(true);
    ctl.setDesignProvider('local-http');
    expect(ctl.saveRemote).toBe(false);
    ctl.setDesignProvider('elevenlabs');

    // Unchecked -> offline POST /api/voices with editable transcript
    ctl.selectPreview('22222222222222222222222222222222');
    ctl.setName('Local Only');
    ctl.setTranscript('Custom local transcript.');
    addSpy.mockResolvedValueOnce({ voice: sampleVoice('local-only', { name: 'Local Only', source: 'design' }) });
    await ctl.saveVoice();
    expect(addSpy).toHaveBeenCalledWith({
      slug: 'local-only',
      name: 'Local Only',
      source: 'design',
      preview_id: '22222222222222222222222222222222',
      transcript: 'Custom local transcript.',
      force: false
    });
    expect(saveRemoteSpy).not.toHaveBeenCalled();

    // New batch resets saveRemote even if previously true
    ctl.setSaveRemote(true);
    keysSpy.mockResolvedValueOnce(sampleKeysView(true));
    designSpy.mockResolvedValueOnce(sampleElevenLabsBatch());
    await ctl.generateDesign();
    await ctl.confirmDesign();
    expect(ctl.saveRemote).toBe(false);

    // Checked -> hides editable transcript input, shows read-only transcript, checks key + confirms, posts save-remote WITHOUT transcript
    ctl.setSaveRemote(true);
    ctl.setName('Hosted Voice');
    ctl.setTranscript('Should not be sent');
    const checkedHtml = render(VoicesPanel, { props: { ctl } }).body;
    expect(checkedHtml).not.toContain('id="voice-transcript"');
    expect(checkedHtml).toContain('Generated ElevenLabs sample transcript');

    keysSpy.mockResolvedValueOnce(sampleKeysView(false));
    await ctl.saveVoice();
    expect(ctl.popupMissing).toEqual(['ELEVENLABS_API_KEY']);
    expect(ctl.saveRemoteConfirm).toBeNull();
    expect(saveRemoteSpy).not.toHaveBeenCalled();

    ctl.afterKeyPopup();
    expect(ctl.saveRemoteConfirm).toEqual({
      preview_id: '11111111111111111111111111111111',
      slug: 'hosted-voice',
      name: 'Hosted Voice'
    });
    expect(saveRemoteSpy).not.toHaveBeenCalled();

    const savedRemote = sampleVoice('hosted-voice', {
      name: 'Hosted Voice',
      source: 'design',
      elevenlabs: { voice_id: 'el_voice_1', ref_sha256: '1'.repeat(64) }
    });
    saveRemoteSpy.mockResolvedValueOnce({ ok: true, voice: savedRemote });
    await ctl.confirmSaveRemote();
    expect(saveRemoteSpy).toHaveBeenCalledTimes(1);
    const sentBody = saveRemoteSpy.mock.calls[0][0];
    expect(sentBody).toEqual({
      preview_id: '11111111111111111111111111111111',
      slug: 'hosted-voice',
      name: 'Hosted Voice',
      force: false,
      confirm: {
        preview_id: '11111111111111111111111111111111',
        slug: 'hosted-voice',
        save_remote: true
      }
    });
    expect('transcript' in sentBody).toBe(false);
  });

  it('P1: structured ElevenLabs design/save failures map missing_key, bad_key, invalid_input, quota, provider_down, and partial-success other', async () => {
    // Pure mapping checks across all failure kinds
    const badKey = hostedVoiceFailureView({ kind: 'bad_key', message: '401', status: 401 });
    expect(badKey.showCheckDetails).toBe(true);
    expect(badKey.text).toContain('text_to_speech');
    expect(badKey.text).toContain('voice_generation');
    expect(badKey.text).toContain('voices_write');

    const invalidInput = hostedVoiceFailureView({
      kind: 'invalid_input',
      message: 'Voice Design requires a paid ElevenLabs plan.',
      status: 400
    });
    expect(invalidInput.showCheckDetails).toBe(false);
    expect(invalidInput.text).toContain('Voice Design requires a paid ElevenLabs plan.');

    const quota = hostedVoiceFailureView({ kind: 'quota', message: 'quota', status: 429 });
    expect(quota.text.toLowerCase()).toContain('elevenlabs');
    expect(quota.showCheckDetails).toBe(false);

    const providerDown = hostedVoiceFailureView({ kind: 'provider_down', message: '503', status: 503 });
    expect(providerDown.text.toLowerCase()).toContain('elevenlabs');
    expect(providerDown.showCheckDetails).toBe(false);

    const partial = hostedVoiceFailureView({
      kind: 'other',
      message: 'created ElevenLabs voice el_123 but failed saving locally',
      status: null
    });
    expect(partial.text).toContain('created ElevenLabs voice el_123');
    expect(partial.text.toLowerCase()).toContain('elevenlabs');

    const genericOther = hostedVoiceFailureView({ kind: 'other', message: 'boom', status: null });
    expect(genericOther.text).not.toBe('');
    expect(genericOther.text).not.toContain('created ElevenLabs voice');

    // Controller missing_key response opens MissingKeyPopup instead of error banner
    vi.spyOn(api, 'keys').mockResolvedValueOnce(sampleKeysView(true));
    vi.spyOn(api, 'designVoice').mockResolvedValueOnce({
      ok: false,
      failure: { kind: 'missing_key', message: 'Missing ELEVENLABS_API_KEY', status: null }
    });
    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.setMode('design');
    ctl.setDesignProvider('elevenlabs');
    ctl.designPrompt = 'Warm British documentary narrator with calm pacing';
    await ctl.generateDesign();
    await ctl.confirmDesign();
    expect(ctl.popupMissing).toEqual(['ELEVENLABS_API_KEY']);
    expect(ctl.designFailureView).toBeNull();
  });

  it('P1: VoicesPanel SSR in ElevenLabs mode gates local-http warning and keeps no comment nodes inside <button>', () => {
    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.loading = false;
    ctl.design = { configured: false, url: null, model: null, problem: 'No local-http server configured.' };
    ctl.setMode('design');
    ctl.setDesignProvider('elevenlabs');
    ctl.designBatch = {
      provider: 'elevenlabs',
      transcript: 'Preview transcript text.',
      design_prompt: 'Warm British documentary narrator with calm pacing',
      previews: sampleElevenLabsBatch().previews
    };
    ctl.selectedPreviewId = '11111111111111111111111111111111';

    const html = render(VoicesPanel, { props: { ctl } }).body;
    expect(html).toContain('Local HTTP (free)');
    expect(html).toContain('ElevenLabs (hosted)');
    expect(html).not.toContain('No local-http server configured.');
    expect(html).toContain('Also save to ElevenLabs account');

    const buttons = html.match(/<button\b[\s\S]*?<\/button>/g) ?? [];
    expect(buttons.length).toBeGreaterThan(0);
    for (const btn of buttons) {
      const withoutSvg = btn.replace(/<svg\b[\s\S]*?<\/svg>/g, '');
      expect(withoutSvg).not.toContain('<!--[');
    }
  });

  it('P1: VoiceAddCard in ElevenLabs design mode shows eleven_multilingual_ttv_v2 (default) model placeholder matching backend default', () => {
    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.setMode('design');
    ctl.setDesignProvider('elevenlabs');

    const html = render(VoiceAddCard, { props: { ctl } }).body;
    expect(html).toContain('eleven_multilingual_ttv_v2 (default)');
    expect(html).not.toContain('eleven_ttv_v3 (default)');
  });
});

describe('Saved Voices ElevenLabs badges, Upload / Unlink / Remote-Delete, and error recovery (WS82 C2)', () => {
  it('P0: Saved Voices derives ElevenLabs link/out-of-sync badges from ref_sha256 vs sha256 and gates Upload vs Unlink buttons without comment nodes in <button>', () => {
    const sha = 'a'.repeat(64);
    const otherSha = 'f'.repeat(64);
    const unlinked = sampleVoice('alice', { name: 'Alice', sha256: sha, elevenlabs: null });
    const linked = sampleVoice('bob', {
      name: 'Bob',
      sha256: sha,
      elevenlabs: { voice_id: 'el_bob', ref_sha256: sha }
    });
    const outOfSync = sampleVoice('carol', {
      name: 'Carol',
      sha256: sha,
      elevenlabs: { voice_id: 'el_carol', ref_sha256: otherSha }
    });

    expect(voiceElevenLabsState(unlinked)).toBe('unlinked');
    expect(voiceElevenLabsState(linked)).toBe('linked');
    expect(voiceElevenLabsState(outOfSync)).toBe('out_of_sync');

    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.loading = false;
    ctl.voices = [unlinked, linked, outOfSync];
    const html = render(VoicesPanel, { props: { ctl } }).body;

    expect(html).toContain('ElevenLabs linked');
    expect(html).toContain('ElevenLabs out of sync');

    // Unlinked row: Upload to ElevenLabs only, no Unlink
    expect(html).toContain('aria-label="Upload Alice to ElevenLabs"');
    expect(html).not.toContain('aria-label="Unlink Alice from ElevenLabs"');

    // Linked row: Unlink ElevenLabs only, NO Upload
    expect(html).toContain('aria-label="Unlink Bob from ElevenLabs"');
    expect(html).not.toContain('aria-label="Upload Bob to ElevenLabs"');

    // Out-of-sync row: Unlink ElevenLabs only, NO Upload
    expect(html).toContain('aria-label="Unlink Carol from ElevenLabs"');
    expect(html).not.toContain('aria-label="Upload Carol to ElevenLabs"');

    // Delete always shown on every row
    expect(html).toContain('aria-label="Delete Alice"');
    expect(html).toContain('aria-label="Delete Bob"');
    expect(html).toContain('aria-label="Delete Carol"');

    // SSR button hydration hygiene
    const buttons = html.match(/<button\b[\s\S]*?<\/button>/g) ?? [];
    expect(buttons.length).toBeGreaterThan(0);
    for (const btn of buttons) {
      const withoutSvg = btn.replace(/<svg\b[\s\S]*?<\/svg>/g, '');
      expect(withoutSvg).not.toContain('<!--[');
    }
  });

  it('P0 [security: paid call without confirm]: Upload to ElevenLabs checks key, transitions MissingKeyPopup to confirm dialog without auto-posting, posts remove_background_noise + confirm { slug, sha256 }, and shows non-blocking requires_verification notice', async () => {
    const keysSpy = vi.spyOn(api, 'keys');
    const uploadSpy = vi.spyOn(api, 'uploadVoiceElevenLabs');
    const sha = 'b'.repeat(64);
    const alice = sampleVoice('alice', { name: 'Alice', sha256: sha, elevenlabs: null });

    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.loading = false;
    ctl.voices = [alice];

    // Missing key -> opens MissingKeyPopup, NEVER auto-posts
    keysSpy.mockResolvedValueOnce(sampleKeysView(false));
    await ctl.requestUploadElevenLabs(alice);
    expect(ctl.popupMissing).toEqual(['ELEVENLABS_API_KEY']);
    expect(ctl.uploadElevenLabsTarget).toBeNull();
    expect(uploadSpy).not.toHaveBeenCalled();

    // MissingKeyPopup.onsaved -> opens Upload confirmation dialog with Remove background noise unchecked, NEVER auto-posts
    ctl.afterKeyPopup();
    expect(ctl.popupMissing).toEqual([]);
    expect(ctl.uploadElevenLabsTarget?.slug).toBe('alice');
    expect(ctl.uploadRemoveBackgroundNoise).toBe(false);
    expect(uploadSpy).not.toHaveBeenCalled();

    // Positive control: toggle Remove background noise and confirm -> posts exact confirm { slug, sha256 }
    ctl.setUploadRemoveBackgroundNoise(true);
    const linkedAlice = sampleVoice('alice', {
      name: 'Alice',
      sha256: sha,
      elevenlabs: { voice_id: 'el_alice', ref_sha256: sha }
    });
    uploadSpy.mockResolvedValueOnce({
      ok: true,
      voice: linkedAlice,
      requires_verification: true
    });
    await ctl.confirmUploadElevenLabs();

    expect(uploadSpy).toHaveBeenCalledTimes(1);
    expect(uploadSpy).toHaveBeenLastCalledWith('alice', {
      name: 'Alice',
      remove_background_noise: true,
      confirm: { slug: 'alice', sha256: sha }
    });
    expect(ctl.uploadElevenLabsTarget).toBeNull();
    expect(ctl.voices[0].elevenlabs).toEqual({ voice_id: 'el_alice', ref_sha256: sha });
    expect(ctl.verificationNotice).not.toBeNull();
    expect(ctl.verificationNotice?.toLowerCase()).toContain('verification');

    const html = render(VoicesPanel, { props: { ctl } }).body;
    expect(html.toLowerCase()).toContain('verification');
  });

  it('P0 [security: paid call without confirm]: Unlink ElevenLabs defaults unchecked for local-only unlink without key check, resets on reopen, and gates remote delete behind key check + confirm { slug, voice_id } without auto-posting', async () => {
    const keysSpy = vi.spyOn(api, 'keys');
    const unlinkSpy = vi.spyOn(api, 'unlinkVoiceElevenLabs');
    const sha = 'c'.repeat(64);
    const bob = sampleVoice('bob', {
      name: 'Bob',
      sha256: sha,
      elevenlabs: { voice_id: 'el_bob', ref_sha256: sha }
    });
    const unlinkedBob = sampleVoice('bob', { name: 'Bob', sha256: sha, elevenlabs: null });

    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.voices = [bob];

    // Opens with unchecked default; local-only unlink does NOT call api.keys()
    ctl.requestUnlinkElevenLabs(bob);
    expect(ctl.unlinkElevenLabsTarget?.slug).toBe('bob');
    expect(ctl.unlinkDeleteRemote).toBe(false);

    unlinkSpy.mockResolvedValueOnce({ ok: true, voice: unlinkedBob });
    await ctl.confirmUnlinkElevenLabs();
    expect(keysSpy).not.toHaveBeenCalled();
    expect(unlinkSpy).toHaveBeenCalledWith('bob', { delete_remote: false });
    expect(ctl.voices[0].elevenlabs).toBeNull();

    // Reopen resets checkbox to unchecked even if previously checked
    ctl.voices = [bob];
    ctl.requestUnlinkElevenLabs(bob);
    ctl.setUnlinkDeleteRemote(true);
    expect(ctl.unlinkDeleteRemote).toBe(true);
    ctl.cancelUnlinkElevenLabs();
    ctl.requestUnlinkElevenLabs(bob);
    expect(ctl.unlinkDeleteRemote).toBe(false);

    // Checked + missing key -> MissingKeyPopup, returns to confirmation dialog without auto-posting
    ctl.setUnlinkDeleteRemote(true);
    keysSpy.mockResolvedValueOnce(sampleKeysView(false));
    await ctl.confirmUnlinkElevenLabs();
    expect(ctl.popupMissing).toEqual(['ELEVENLABS_API_KEY']);
    expect(unlinkSpy).toHaveBeenCalledTimes(1);

    ctl.afterKeyPopup();
    expect(ctl.popupMissing).toEqual([]);
    expect(ctl.unlinkElevenLabsTarget?.slug).toBe('bob');
    expect(ctl.unlinkDeleteRemote).toBe(true);
    expect(unlinkSpy).toHaveBeenCalledTimes(1);

    // Positive control: key present -> posts delete_remote: true + confirm { slug, voice_id }
    keysSpy.mockResolvedValueOnce(sampleKeysView(true));
    unlinkSpy.mockResolvedValueOnce({ ok: true, voice: unlinkedBob });
    await ctl.confirmUnlinkElevenLabs();
    expect(unlinkSpy).toHaveBeenCalledTimes(2);
    expect(unlinkSpy).toHaveBeenLastCalledWith('bob', {
      delete_remote: true,
      confirm: { slug: 'bob', voice_id: 'el_bob' }
    });
    expect(ctl.unlinkElevenLabsTarget).toBeNull();
    expect(ctl.voices[0].elevenlabs).toBeNull();
  });

  it('P0 [security: paid call without confirm]: VoiceDeleteDialog shows linked voice_id with unchecked-by-default remote delete, keeps DELETE /api/voices/{slug} when unchecked, and gates POST /api/voices/{slug}/delete behind key check + confirm { slug, voice_id } without auto-posting', async () => {
    const keysSpy = vi.spyOn(api, 'keys');
    const deleteLocalSpy = vi.spyOn(api, 'deleteVoice');
    const deleteRemoteSpy = vi.spyOn(api, 'deleteVoiceRemote');
    const sha = 'd'.repeat(64);
    const linked = sampleVoice('carol', {
      name: 'Carol',
      sha256: sha,
      elevenlabs: { voice_id: 'el_carol_99', ref_sha256: sha }
    });
    const unlinked = sampleVoice('dave', { name: 'Dave', sha256: sha, elevenlabs: null });

    // SSR: linked voice shows voice_id and remote-delete checkbox; unlinked voice does not
    const linkedDialogHtml = render(VoiceDeleteDialog, {
      props: {
        voice: linked,
        deleting: false,
        deleteRemote: false,
        error: null,
        onconfirm: () => undefined,
        oncancel: () => undefined
      }
    }).body;
    expect(linkedDialogHtml).toContain('el_carol_99');
    expect(linkedDialogHtml).toContain('Also delete from ElevenLabs account');

    const unlinkedDialogHtml = render(VoiceDeleteDialog, {
      props: {
        voice: unlinked,
        deleting: false,
        deleteRemote: false,
        error: null,
        onconfirm: () => undefined,
        oncancel: () => undefined
      }
    }).body;
    expect(unlinkedDialogHtml).not.toContain('Also delete from ElevenLabs account');

    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.voices = [linked, unlinked];

    // Reopen resets checkbox to unchecked
    ctl.requestDelete(linked);
    expect(ctl.deleteRemote).toBe(false);
    ctl.setDeleteRemote(true);
    expect(ctl.deleteRemote).toBe(true);
    ctl.cancelDelete();
    ctl.requestDelete(linked);
    expect(ctl.deleteRemote).toBe(false);

    // Unchecked -> local DELETE /api/voices/{slug} without key check
    deleteLocalSpy.mockResolvedValueOnce({ deleted: 'carol' });
    await ctl.confirmDelete();
    expect(keysSpy).not.toHaveBeenCalled();
    expect(deleteLocalSpy).toHaveBeenCalledWith('carol');
    expect(deleteRemoteSpy).not.toHaveBeenCalled();

    // Checked + missing key -> MissingKeyPopup, returns to confirmation dialog without auto-posting
    ctl.voices = [linked];
    ctl.requestDelete(linked);
    ctl.setDeleteRemote(true);
    keysSpy.mockResolvedValueOnce(sampleKeysView(false));
    await ctl.confirmDelete();
    expect(ctl.popupMissing).toEqual(['ELEVENLABS_API_KEY']);
    expect(deleteRemoteSpy).not.toHaveBeenCalled();

    ctl.afterKeyPopup();
    expect(ctl.popupMissing).toEqual([]);
    expect(ctl.deleteTarget?.slug).toBe('carol');
    expect(ctl.deleteRemote).toBe(true);
    expect(deleteRemoteSpy).not.toHaveBeenCalled();

    // Positive control: key present -> posts POST /api/voices/{slug}/delete with confirm { slug, voice_id }
    keysSpy.mockResolvedValueOnce(sampleKeysView(true));
    deleteRemoteSpy.mockResolvedValueOnce({ ok: true, deleted: 'carol' });
    await ctl.confirmDelete();
    expect(deleteRemoteSpy).toHaveBeenCalledTimes(1);
    expect(deleteRemoteSpy).toHaveBeenLastCalledWith('carol', {
      delete_remote: true,
      confirm: { slug: 'carol', voice_id: 'el_carol_99' }
    });
    expect(ctl.deleteTarget).toBeNull();
    expect(ctl.voices).toEqual([]);
  });

  it('P1: structured ElevenLabs failures across Upload, Unlink, and Delete map missing_key, bad_key (with Check my details + scopes), invalid_input, quota, provider_down, and partial-success deleted reconciliation', async () => {
    // Partial-success deleted reconciliation uses non-duplicate copy
    const deletedPartial = hostedVoiceFailureView({
      kind: 'other',
      message: 'deleted ElevenLabs voice el_789 but failed updating local library',
      status: null
    });
    expect(deletedPartial.text).toContain('deleted ElevenLabs voice el_789');
    expect(deletedPartial.text.toLowerCase()).not.toContain('duplicate');

    const sha = 'e'.repeat(64);
    const alice = sampleVoice('alice', { name: 'Alice', sha256: sha, elevenlabs: null });
    const bob = sampleVoice('bob', {
      name: 'Bob',
      sha256: sha,
      elevenlabs: { voice_id: 'el_bob', ref_sha256: sha }
    });

    const ctl = new VoicesController({ jobsBusy: () => false });
    ctl.voices = [alice, bob];

    // 1. Upload bad_key -> Check my details + scopes; invalid_input -> direct server message
    vi.spyOn(api, 'keys').mockResolvedValue(sampleKeysView(true));
    const uploadSpy = vi.spyOn(api, 'uploadVoiceElevenLabs');

    await ctl.requestUploadElevenLabs(alice);
    uploadSpy.mockResolvedValueOnce({
      ok: false,
      failure: { kind: 'bad_key', message: '401', status: 401 }
    });
    await ctl.confirmUploadElevenLabs();
    expect(ctl.uploadElevenLabsFailureView?.showCheckDetails).toBe(true);
    expect(ctl.uploadElevenLabsFailureView?.text).toContain('text_to_speech');
    expect(ctl.uploadElevenLabsFailureView?.text).toContain('voice_generation');
    expect(ctl.uploadElevenLabsFailureView?.text).toContain('voices_write');

    const uploadDialogHtml = render(VoiceElevenLabsDialog, {
      props: {
        uploadTarget: alice,
        uploadFailureView: ctl.uploadElevenLabsFailureView,
        onconfirmUpload: () => undefined,
        oncancelUpload: () => undefined,
        oncheckDetails: () => undefined
      }
    }).body;
    expect(uploadDialogHtml).toContain('Check my details');

    uploadSpy.mockResolvedValueOnce({
      ok: false,
      failure: {
        kind: 'invalid_input',
        message: 'Instant Voice Cloning requires an ElevenLabs Starter plan or higher.',
        status: 403
      }
    });
    await ctl.confirmUploadElevenLabs();
    expect(ctl.uploadElevenLabsFailureView?.text).toContain('Starter plan or higher');
    expect(ctl.uploadElevenLabsFailureView?.showCheckDetails).toBe(false);

    // 2. Unlink missing_key -> MissingKeyPopup; quota / provider_down -> provider recovery text
    const unlinkSpy = vi.spyOn(api, 'unlinkVoiceElevenLabs');
    ctl.requestUnlinkElevenLabs(bob);
    ctl.setUnlinkDeleteRemote(true);
    unlinkSpy.mockResolvedValueOnce({
      ok: false,
      failure: { kind: 'missing_key', message: 'Missing key', status: null }
    });
    await ctl.confirmUnlinkElevenLabs();
    expect(ctl.popupMissing).toEqual(['ELEVENLABS_API_KEY']);
    expect(ctl.unlinkElevenLabsFailureView).toBeNull();
    ctl.afterKeyPopup();
    expect(ctl.unlinkElevenLabsTarget?.slug).toBe('bob');

    unlinkSpy.mockResolvedValueOnce({
      ok: false,
      failure: { kind: 'quota', message: '429', status: 429 }
    });
    await ctl.confirmUnlinkElevenLabs();
    expect(ctl.unlinkElevenLabsFailureView?.text.toLowerCase()).toContain('elevenlabs');

    unlinkSpy.mockResolvedValueOnce({
      ok: false,
      failure: { kind: 'provider_down', message: '503', status: 503 }
    });
    await ctl.confirmUnlinkElevenLabs();
    expect(ctl.unlinkElevenLabsFailureView?.text.toLowerCase()).toContain('elevenlabs');

    // 3. Delete remote partial-success "deleted ElevenLabs voice " -> surfaces reconciliation in VoiceDeleteDialog
    const deleteRemoteSpy = vi.spyOn(api, 'deleteVoiceRemote');
    ctl.requestDelete(bob);
    ctl.setDeleteRemote(true);
    deleteRemoteSpy.mockResolvedValueOnce({
      ok: false,
      failure: {
        kind: 'other',
        message: 'deleted ElevenLabs voice el_bob but local removal failed',
        status: null
      }
    });
    await ctl.confirmDelete();
    expect(ctl.deleteFailureView?.text).toContain('deleted ElevenLabs voice el_bob');

    const deleteDialogHtml = render(VoiceDeleteDialog, {
      props: {
        voice: bob,
        deleteRemote: true,
        failureView: ctl.deleteFailureView,
        onconfirm: () => undefined,
        oncancel: () => undefined
      }
    }).body;
    expect(deleteDialogHtml).toContain('deleted ElevenLabs voice el_bob');
  });
});
