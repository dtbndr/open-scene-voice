// Qwen in the web client (WS54 slice C). Each row pins a P1 UX rule named in its title.
import { describe, expect, it } from 'vitest';
import type { Catalog } from '../src/lib/api/types';
import { providerName } from '../src/lib/voice/failure';
import { VoiceController } from '../src/lib/voice/controller.svelte';
import { MODEL_LABELS, SHORT_LABELS, defaultVoice, localNotReady, localNotReadyText } from '../src/lib/voice/flow';

const QWEN_VOICES = ['serena', 'vivian', 'uncle_fu', 'ryan', 'aiden', 'ono_anna', 'sohee', 'eric', 'dylan'];
const qwen: Catalog['providers'][string] = {
  id: 'qwen',
  models: ['qwen3-tts-customvoice'],
  env_names: [],
  voices: QWEN_VOICES,
  accepts_language: false,
  accepts_instruction: false,
  installed: { 'qwen3-tts-customvoice': false }
};

describe('Qwen voice screen', () => {
  it('P1 a failure on Qwen names Qwen, never Google Cloud or Kokoro', () => {
    expect(providerName(qwen)).toBe('qwen');
  });

  it('P1 Qwen starts on ryan whatever the list order', () => {
    expect(defaultVoice(QWEN_VOICES)).toBe('ryan');
  });

  it('P1 the not-ready sentence is the Qwen BYOLI text; labels and the installed flag drive it', () => {
    expect(localNotReadyText('qwen3-tts-customvoice')).toBe(
      'Qwen is not ready on this computer yet. Open Local tools to see what is missing or set its model.'
    );
    expect(MODEL_LABELS['qwen3-tts-customvoice']).toBe('Qwen3-TTS (on this computer)');
    expect(SHORT_LABELS['qwen3-tts-customvoice']).toBe('Qwen');
    expect(localNotReady(qwen, 'qwen3-tts-customvoice')).toBe(true);
    expect(localNotReady({ ...qwen, installed: { 'qwen3-tts-customvoice': true } }, 'qwen3-tts-customvoice')).toBe(false);
  });

  it('P1 Kokoro sentence stays byte for byte (no Apple Silicon line)', () => {
    expect(localNotReadyText('kokoro')).toBe(
      'Kokoro is not ready on this computer yet. Open Local tools to see what is missing.'
    );
  });

  it('P1 Voice the rest reads the locked Qwen model: not ready though the chosen radio is ready', () => {
    const ctrl = new VoiceController(() => 'p');
    ctrl.catalog = {
      default_language: 'en-GB',
      providers: {
        kokoro: { id: 'kokoro', models: ['kokoro'], env_names: [], voices: ['af_heart'], accepts_language: false, accepts_instruction: false, installed: { kokoro: true } },
        qwen
      }
    };
    ctrl.detail = { audio: { settings: { model: 'qwen3-tts-customvoice' }, scenes: [] } } as never;
    ctrl.voice.mode = 'rest';
    ctrl.voice.modelId = 'kokoro';
    expect(ctrl.notReady).toBe(true);
  });
});
