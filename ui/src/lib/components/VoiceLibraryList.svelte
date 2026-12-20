<script lang="ts">
  // Stored Voice Library list with Play/Pause, Try handoff, ElevenLabs link badges/actions, and Delete (WS79 C, WS82 C2).
  import Pause from '@lucide/svelte/icons/pause';
  import Play from '@lucide/svelte/icons/play';
  import Sparkles from '@lucide/svelte/icons/sparkles';
  import Trash2 from '@lucide/svelte/icons/trash-2';
  import Unlink from '@lucide/svelte/icons/unlink';
  import Upload from '@lucide/svelte/icons/upload';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';
  import { voiceElevenLabsState, type VoicesController } from '$lib/voices/controller.svelte';

  let { ctl }: { ctl: VoicesController } = $props();

  const SOURCE_LABELS: Record<string, string> = {
    upload: 'Upload',
    record: 'Recorded',
    design: 'Designed'
  };
</script>

<section class={PANEL} aria-labelledby="voice-library-heading">
  <div class="flex items-center justify-between gap-2">
    <h2 id="voice-library-heading" class="h5">Saved voices</h2>
    <span class="text-sm tabular-nums opacity-70">{ctl.voices.length} {ctl.voices.length === 1 ? 'voice' : 'voices'}</span>
  </div>

  {#if ctl.verificationNotice}
    <p class="preset-tonal-warning rounded-base px-3 py-2 text-sm" role="status">
      {ctl.verificationNotice}
    </p>
  {/if}

  {#if ctl.libraryNotice}
    <p class="text-sm text-success-950-50" role="status">{ctl.libraryNotice}</p>
  {/if}

  {#if ctl.libraryError}
    <p class="text-sm text-error-950-50" role="alert">{ctl.libraryError}</p>
  {/if}

  {#if ctl.voices.length === 0}
    <p class="text-sm opacity-80">
      No saved voices yet. Upload a 1.5–30 second reference clip, record from your mic, or design one above.
    </p>
  {:else}
    <ul class="divide-y divide-surface-200-800">
      {#each ctl.voices as voice (voice.slug)}
        {@const playing = ctl.isVoicePlaying(voice.slug)}
        {@const linkState = voiceElevenLabsState(voice)}
        <li class="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
          <div class="min-w-0 flex-1 space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-medium truncate">{voice.name}</span>
              <code class="badge preset-tonal text-xs">{voice.slug}</code>
              <span class="badge preset-tonal text-xs">{SOURCE_LABELS[voice.source] ?? voice.source}</span>
              {#if linkState === 'linked'}
                <span class="badge preset-tonal-primary text-xs">ElevenLabs linked</span>
              {:else if linkState === 'out_of_sync'}
                <span class="badge preset-tonal-warning text-xs">ElevenLabs out of sync</span>
              {/if}
              <span class="text-xs tabular-nums opacity-70">{voice.duration_s.toFixed(1)}s</span>
            </div>
            {#if voice.transcript}
              <p class="text-xs opacity-75 truncate">{voice.transcript}</p>
            {:else if voice.design_prompt}
              <p class="text-xs opacity-75 truncate">{voice.design_prompt}</p>
            {/if}
          </div>

          <div class="flex shrink-0 flex-wrap items-center gap-2">
            {#if playing}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => ctl.toggleVoicePlayback(voice.slug)}
                aria-label={`Pause ${voice.name}`}
              ><Pause size={15} aria-hidden="true" />Pause</button>
            {:else}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => ctl.toggleVoicePlayback(voice.slug)}
                aria-label={`Play ${voice.name}`}
              ><Play size={15} aria-hidden="true" />Play</button>
            {/if}

            <button
              type="button"
              class="btn btn-sm preset-tonal {FOCUS_RING}"
              onclick={() => ctl.tryVoice(voice.slug)}
            ><Sparkles size={15} aria-hidden="true" />Try</button>

            {#if linkState === 'unlinked'}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => void ctl.requestUploadElevenLabs(voice)}
                disabled={ctl.checkingKeys || ctl.uploadingElevenLabs || ctl.unlinkingElevenLabs || ctl.jobsBusy}
                aria-label={`Upload ${voice.name} to ElevenLabs`}
              ><Upload size={15} aria-hidden="true" />Upload to ElevenLabs</button>
            {:else}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => ctl.requestUnlinkElevenLabs(voice)}
                disabled={ctl.uploadingElevenLabs || ctl.unlinkingElevenLabs || ctl.jobsBusy}
                aria-label={`Unlink ${voice.name} from ElevenLabs`}
              ><Unlink size={15} aria-hidden="true" />Unlink ElevenLabs</button>
            {/if}

            <button
              type="button"
              class="btn btn-sm preset-tonal {FOCUS_RING}"
              onclick={() => ctl.requestDelete(voice)}
              aria-label={`Delete ${voice.name}`}
            ><Trash2 size={15} aria-hidden="true" />Delete</button>
          </div>
        </li>
      {/each}
    </ul>
  {/if}
</section>
