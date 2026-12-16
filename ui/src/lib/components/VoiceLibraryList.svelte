<script lang="ts">
  // Stored Voice Library list with Play/Pause, Try handoff, and Delete actions (WS79 slice C).
  import Pause from '@lucide/svelte/icons/pause';
  import Play from '@lucide/svelte/icons/play';
  import Sparkles from '@lucide/svelte/icons/sparkles';
  import Trash2 from '@lucide/svelte/icons/trash-2';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';
  import type { VoicesController } from '$lib/voices/controller.svelte';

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

  {#if ctl.voices.length === 0}
    <p class="text-sm opacity-80">
      No saved voices yet. Upload a 1.5–30 second reference clip, record from your mic, or design one above.
    </p>
  {:else}
    <ul class="divide-y divide-surface-200-800">
      {#each ctl.voices as voice (voice.slug)}
        {@const playing = ctl.isVoicePlaying(voice.slug)}
        <li class="flex flex-wrap items-center justify-between gap-3 py-3 first:pt-0 last:pb-0">
          <div class="min-w-0 flex-1 space-y-1">
            <div class="flex flex-wrap items-center gap-2">
              <span class="font-medium truncate">{voice.name}</span>
              <code class="badge preset-tonal text-xs">{voice.slug}</code>
              <span class="badge preset-tonal text-xs">{SOURCE_LABELS[voice.source] ?? voice.source}</span>
              <span class="text-xs tabular-nums opacity-70">{voice.duration_s.toFixed(1)}s</span>
            </div>
            {#if voice.transcript}
              <p class="text-xs opacity-75 truncate">{voice.transcript}</p>
            {:else if voice.design_prompt}
              <p class="text-xs opacity-75 truncate">{voice.design_prompt}</p>
            {/if}
          </div>

          <div class="flex shrink-0 items-center gap-2">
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
