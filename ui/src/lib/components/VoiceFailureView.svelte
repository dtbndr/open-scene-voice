<script lang="ts">
  // The voicing failure view: wording and buttons come from `voiceFailureView` (pure). "Check my details" opens the Keys
  // dialog in place; saving there starts nothing, and "Try again" is the only way on.
  import KeysDialog from '$lib/components/KeysDialog.svelte';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';
  import { FAILURE_WORDS, keysDialogProvider, primaryButton, type ProviderName, type VoiceFailureView } from '$lib/voice/failure';
  let {
    failure,
    provider,
    ontryagain,
    onback
  }: { failure: VoiceFailureView; provider: ProviderName; ontryagain: () => void; onback: () => void } = $props();
  let keysOpen = $state(false);
  const primary = $derived(primaryButton(failure.buttons));
</script>

<section class={PANEL}>
  {#if failure.heading}<p><strong>{failure.heading}</strong></p>{/if}
  <p class="text-error-950-50" role="alert">{failure.text}</p>
  <div class="flex flex-wrap gap-2 pt-2">
    {#each failure.buttons as button (button)}
      {#if button === 'tryAgain'}
        <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" onclick={ontryagain}>{FAILURE_WORDS.tryAgain}</button>
      {:else if button === 'checkDetails'}
        <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => (keysOpen = true)}>{FAILURE_WORDS.checkDetails}</button>
      {:else}
        <button type="button" class="btn {primary === 'back' ? 'preset-filled-primary-500' : 'preset-tonal'} {FOCUS_RING}" onclick={onback}>{FAILURE_WORDS.back}</button>
      {/if}
    {/each}
  </div>
</section>
<KeysDialog bind:open={keysOpen} provider={keysDialogProvider(provider)} />
