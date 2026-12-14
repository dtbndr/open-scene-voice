<script lang="ts">
  // Voice done (owner ruling 4, WS57): "Every scene is voiced." as a summary card with the voice, the model and the
  // voiced-scene count, and the page's existing actions inside it. One primary: the way on to Review. "Start again" is
  // shown only when the page passes `onrestart` (the full view with the server's restart gate), exactly as before.
  import ArrowRight from '@lucide/svelte/icons/arrow-right';
  import CircleCheck from '@lucide/svelte/icons/circle-check';
  import type { AudioSettings, Catalog } from '$lib/api/types';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';
  import { VOICE_WORDS, modelLabel } from '$lib/voice/flow';

  let {
    settings,
    catalog = null,
    voiced,
    reviewHref,
    onrestart
  }: { settings: AudioSettings | null; catalog?: Catalog | null; voiced: number; reviewHref: string | null; onrestart?: () => void } = $props();

  const model = $derived(settings?.model ? modelLabel(catalog, settings.model, true) : '');
</script>

<section class={PANEL}>
  <h2 class="h5 flex items-center gap-2"><CircleCheck size={20} class="text-success-800-200" aria-hidden="true" />{VOICE_WORDS.fullyVoiced}</h2>
  <dl class="grid max-w-xl grid-cols-[8rem_1fr] gap-x-2 gap-y-1">
    {#if settings?.voice}
      <dt class="opacity-80">{VOICE_WORDS.voice}</dt>
      <dd class="m-0">{settings.voice}</dd>
    {/if}
    {#if model}
      <dt class="opacity-80">{VOICE_WORDS.doneModel}</dt>
      <dd class="m-0">{model}</dd>
    {/if}
    <dt class="opacity-80">{VOICE_WORDS.doneScenes}</dt>
    <dd class="m-0">{voiced}</dd>
  </dl>
  {#if reviewHref || onrestart}
    <div class="flex flex-wrap items-center gap-2 pt-2">
      {#if reviewHref}
        <a class="btn preset-filled-primary-500 {FOCUS_RING}" href={reviewHref}>{VOICE_WORDS.toReview}<ArrowRight size={16} aria-hidden="true" /></a>
      {/if}
      {#if onrestart}
        <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={onrestart}>{VOICE_WORDS.startAgain}</button>
      {/if}
    </div>
  {/if}
</section>
