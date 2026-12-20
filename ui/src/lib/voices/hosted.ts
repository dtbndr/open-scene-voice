// Pure hosted ElevenLabs voice helpers, types, and copy (WS82).
import type { HostedVoiceFailure, VoiceDesignPreviewItem, VoiceDesignProvider, VoiceRecord } from '$lib/api/types';

export type VoiceElevenLabsLinkState = 'unlinked' | 'linked' | 'out_of_sync';

export interface VoiceDesignBatch {
  provider: VoiceDesignProvider;
  transcript: string;
  design_prompt: string;
  previews: VoiceDesignPreviewItem[];
}

export interface VoiceDesignConfirmSnapshot {
  prompt: string;
  text: string | null;
  model: string | null;
}

export interface VoiceSaveRemoteConfirmSnapshot {
  preview_id: string;
  slug: string;
  name?: string;
}

export interface HostedVoiceFailureView {
  text: string;
  showCheckDetails: boolean;
}

export const ELEVENLABS_PROMPT_MIN_CHARS = 20;
export const ELEVENLABS_PROMPT_MAX_CHARS = 1000;
export const ELEVENLABS_TEXT_MIN_CHARS = 100;
export const ELEVENLABS_TEXT_MAX_CHARS = 1000;

export const REQUIRES_VERIFICATION_NOTICE =
  'Uploaded to ElevenLabs, but ElevenLabs requires account verification before this voice can synthesize.';

export function voiceElevenLabsState(voice: VoiceRecord): VoiceElevenLabsLinkState {
  if (voice.elevenlabs === null) return 'unlinked';
  return voice.elevenlabs.ref_sha256 === voice.sha256 ? 'linked' : 'out_of_sync';
}

export function hostedVoiceFailureView(failure: HostedVoiceFailure): HostedVoiceFailureView {
  switch (failure.kind) {
    case 'bad_key':
      return {
        text: 'ElevenLabs did not accept your key or it lacks the required permissions. Check that your key includes text_to_speech, voice_generation, and voices_write.',
        showCheckDetails: true
      };
    case 'invalid_input':
      return {
        text: failure.message || 'ElevenLabs rejected this request. Check your input and try again.',
        showCheckDetails: false
      };
    case 'quota':
      return {
        text: 'Your ElevenLabs allowance or voice slots are used up. Add credit, free a voice slot, or wait for your allowance to renew, then try again.',
        showCheckDetails: false
      };
    case 'provider_down':
      return {
        text: 'ElevenLabs did not answer. Try again in a minute.',
        showCheckDetails: false
      };
    case 'missing_key':
      return {
        text: 'Add your ElevenLabs key to continue.',
        showCheckDetails: true
      };
    default: {
      if (failure.message.startsWith('created ElevenLabs voice ')) {
        return {
          text: `${failure.message} Check your ElevenLabs Voice Library before retrying to avoid duplicates.`,
          showCheckDetails: false
        };
      }
      if (failure.message.startsWith('deleted ElevenLabs voice ')) {
        return {
          text: `${failure.message} Refresh or check your local Voice Library and ElevenLabs account before retrying.`,
          showCheckDetails: false
        };
      }
      return {
        text: 'ElevenLabs could not finish this request. Try again.',
        showCheckDetails: false
      };
    }
  }
}
