<script lang="ts">
  // The pack failure view: wording and buttons come from the pure view in `$lib/pack/failure`. One primary: Try again; every other action is tonal.
  import PageHeader from '$lib/components/PageHeader.svelte';
  import type { PackFailureView as PackFailureShape } from '$lib/pack/failure';
  import { PACK_WORDS } from '$lib/pack/words';
  import { SUBTITLES } from '$lib/shell/words';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';

  let { failure, ontryagain, onback }: { failure: PackFailureShape; ontryagain: () => void; onback: () => void } = $props();
</script>

<PageHeader title={PACK_WORDS.title} subtitle={SUBTITLES.pack} />
<section class={PANEL}>
  <p><strong>{failure.heading}</strong></p>
  <p class="text-error-950-50" role="alert">{failure.text}</p>
  <div class="flex flex-wrap gap-2 pt-2">
    {#each failure.buttons as button (button)}
      {#if button === 'tryAgain'}
        <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" onclick={ontryagain}>{PACK_WORDS.tryAgain}</button>
      {:else}
        <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={onback}>{PACK_WORDS.back}</button>
      {/if}
    {/each}
  </div>
</section>
