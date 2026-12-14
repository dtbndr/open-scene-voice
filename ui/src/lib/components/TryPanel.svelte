<script lang="ts">
  // Top-level /try page body: shared VoicePicker, local-tools status banner, and AuditionStrip.
  import AuditionStrip from '$lib/components/AuditionStrip.svelte';
  import LoadingState from '$lib/components/LoadingState.svelte';
  import VoicePicker from '$lib/components/VoicePicker.svelte';
  import type { TryController } from '$lib/audition/try.svelte';
  import { VOICE_WORDS, isChecking, localNotReady, localNotReadyText } from '$lib/voice/flow';

  let { ctl }: { ctl: TryController } = $props();
</script>

{#if ctl.problem}
  <p class="text-error-950-50" role="alert">{ctl.problem}</p>
{:else if !ctl.catalog}
  <LoadingState />
{:else}
  <div class="space-y-4">
    <VoicePicker catalog={ctl.catalog} model={ctl.voice} />

    {#if isChecking(ctl.activeSpec)}
      <p class="preset-tonal rounded-base px-3 py-2" role="status">{VOICE_WORDS.checkingLocal}</p>
    {:else if localNotReady(ctl.activeSpec, ctl.activeModel)}
      <p class="preset-tonal-warning rounded-base px-3 py-2" role="status">
        {localNotReadyText(ctl.activeModel, ctl.catalog)} <a href="/tools" class="underline font-medium">{VOICE_WORDS.openLocalTools}</a>
      </p>
    {/if}

    <AuditionStrip ctl={ctl.audition} catalog={ctl.catalog} />
  </div>
{/if}
