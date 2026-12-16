// Voices workspace controller, layout nav, and SSR contracts (WS79 slice C).
// Every test names its P0/P1 rule or named security criterion per AGENTS.md.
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
import type { VoiceDesignResponse, VoiceRecord, VoicesView } from '../src/lib/api/types';
import { setPendingTryVoice, takePendingTryVoice } from '../src/lib/app.svelte';
import VoiceDeleteDialog from '../src/lib/components/VoiceDeleteDialog.svelte';
import VoicesPanel from '../src/lib/components/VoicesPanel.svelte';
import { Player, type AudioEventName, type AudioLike } from '../src/lib/player.svelte';
import { SHELL_WORDS } from '../src/lib/shell/words';
import type { EncodedVoiceAudio } from '../src/lib/voices/audio';
import {
  VOICE_DRAFT_ORDINAL,
  VOICE_LIBRARY_ORDINAL,
  VoicesController,
  takeSelectedFile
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
      id: 'preview1234',
      audio_url: '/api/voices/design/previews/preview1234.wav',
      duration_s: 3.4,
      sha256: 'b'.repeat(64),
      transcript: 'Default preview line.',
      design_prompt: 'Crisp British documentary voice'
    };
    designSpy.mockResolvedValueOnce(preview);
    await ctl.generateDesign();

    expect(designSpy).toHaveBeenCalledWith({ prompt: 'Crisp British documentary voice' });
    expect(ctl.designPreview).toEqual(preview);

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
      id: 'preview999',
      audio_url: '/api/voices/design/previews/preview999.wav',
      duration_s: 3.1,
      sha256: 'c'.repeat(64),
      transcript: 'Hello.',
      design_prompt: 'Calm studio voice'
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
      id: 'preview-ws',
      audio_url: '/api/voices/design/previews/preview-ws.wav',
      duration_s: 2.5,
      sha256: 'd'.repeat(64),
      transcript: 'Hello world.',
      design_prompt: 'Warm narrator slow cadence steady tone'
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
