// Voicing failure views (pure): wording and buttons per failure kind and provider. Not the beats wording.
// APPROVED (spec "Waiting and errors"): ElevenLabs provider_down and quota, with their buttons.
// PROPOSED (owner gate): everything marked below.
import { FIXED_MESSAGE } from '../api/errors';
import type { Catalog, ProjectDetail } from '../api/types';
import { isLocal, type VoiceFailure, type VoiceMode } from './flow';
export type ProviderName = 'openrouter' | 'deepgram' | 'elevenlabs' | 'local_http' | 'local';
export type FailureButton = 'checkDetails' | 'tryAgain' | 'back';
export type FailureContext = 'project' | 'audition';
export interface VoiceFailureView {
  heading?: string;
  text: string;
  buttons: FailureButton[];
}
const NAMES: Record<ProviderName, string> = {
  openrouter: 'OpenRouter',
  deepgram: 'Deepgram',
  elevenlabs: 'ElevenLabs',
  local_http: 'Local HTTP server',
  local: 'Local voice'
};
export const FAILURE_WORDS = {
  openRouterBadKey: 'OpenRouter did not accept your key. Check that you pasted all of it.',
  deepgramBadKey: 'Deepgram did not accept your key. Check that you pasted all of it.',
  elevenBadKey: 'ElevenLabs did not accept your key. Check that you pasted all of it and that the account is active.', // PROPOSED
  invalidHeading: 'SceneVoice could not voice this script.', // PROPOSED
  invalidAuditionHeading: 'SceneVoice could not voice this sample.',
  generic: 'Voicing did not finish. Scenes already voiced are kept.', // PROPOSED
  auditionGeneric: 'Could not voice this sample. Check your voice and model settings or terminal output for details, then try again.',
  auditionLocalHttpGeneric: 'Could not voice this sample. Check your local server logs for details, then try again.',
  checkDetails: 'Check my details',
  tryAgain: 'Try again',
  back: 'Back'
} as const;
/** Which provider a catalog entry is: a local spec matches its id (local_http, else local); hosted matches OPENROUTER_API_KEY, DEEPGRAM_API_KEY, else ElevenLabs. */
export function providerName(spec: Catalog['providers'][string] | null): ProviderName {
  if (isLocal(spec)) {
    if (spec?.id === 'local_http') return 'local_http';
    return 'local';
  }
  if (spec?.env_names.includes('OPENROUTER_API_KEY')) return 'openrouter';
  if (spec?.env_names.includes('DEEPGRAM_API_KEY')) return 'deepgram';
  return 'elevenlabs';
}
export function voiceFailureView(
  failure: VoiceFailure,
  provider: ProviderName,
  context: FailureContext = 'project'
): VoiceFailureView {
  const name = NAMES[provider];
  const audition = context === 'audition';
  const fallback = audition
    ? provider === 'local_http'
      ? FAILURE_WORDS.auditionLocalHttpGeneric
      : FAILURE_WORDS.auditionGeneric
    : FAILURE_WORDS.generic;
  switch (failure.kind) {
    case 'bad_key':
      return {
        text:
          provider === 'openrouter'
            ? FAILURE_WORDS.openRouterBadKey
            : provider === 'deepgram'
              ? FAILURE_WORDS.deepgramBadKey
              : FAILURE_WORDS.elevenBadKey,
        buttons: ['checkDetails', 'tryAgain']
      };
    case 'provider_down':
      return {
        text: audition
          ? `${name} did not answer. Try again in a minute.`
          : `${name} did not answer. Scenes already voiced are kept. Try again in a minute.`,
        buttons: ['tryAgain', 'back']
      };
    case 'quota':
      return {
        text: audition
          ? `Your ${name} allowance is used up. Add credit or wait for your allowance to renew, then try again.`
          : `Your ${name} allowance is used up. Scenes already voiced are kept. Add credit or wait for your allowance to renew, then try again.`,
        buttons: ['tryAgain']
      };
    case 'invalid_input':
      return {
        heading: audition ? FAILURE_WORDS.invalidAuditionHeading : FAILURE_WORDS.invalidHeading,
        text: failure.message || fallback,
        buttons: ['back']
      };
    default: // other (and missing_key, which the flow sends to the popup instead)
      return { text: failure.message !== '' && failure.message !== FIXED_MESSAGE ? failure.message : fallback, buttons: ['back'] };
  }
}
/** The one filled orange primary of a failure view: Try again when offered, else Back when it is the only way on, else none. */
export function primaryButton(buttons: FailureButton[]): FailureButton | null {
  if (buttons.includes('tryAgain')) return 'tryAgain';
  return buttons.length === 1 && buttons[0] === 'back' ? 'back' : null;
}
/** Which key dialog row opens from a voice failure. */
export function keysDialogProvider(provider: ProviderName): 'openrouter' | 'deepgram' | 'elevenlabs' {
  if (provider === 'openrouter') return 'openrouter';
  if (provider === 'deepgram') return 'deepgram';
  return 'elevenlabs';
}

/** The mode "Try again" reopens: after a partial run the rest (when the server allows it); else the same mode. */
export function tryAgainMode(can: ProjectDetail['can'], mode: VoiceMode): VoiceMode {
  return (mode === 'all' || mode === 'restart') && can?.synth?.rest === true ? 'rest' : mode;
}
