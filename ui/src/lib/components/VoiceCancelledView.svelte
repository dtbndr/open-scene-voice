<script lang="ts">
  // The cancelled run: which scenes were kept and which were not, the quota note, and the two offers the server's `can`
  // allows. Pressing an offer never posts a job; the page opens a fresh choice or confirmation.
  import { CANCELLED_WORDS, cancelledText } from '$lib/voice/cancelled';
  import type { VoiceMode } from '$lib/voice/flow';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';

  let {
    voiced,
    unvoiced,
    offers,
    local = false,
    onoffer,
    onback
  }: {
    voiced: number[];
    unvoiced: number[];
    offers: VoiceMode[];
    /** A local voice costs no quota, so the note is left out. */
    local?: boolean;
    onoffer: (mode: VoiceMode) => void;
    onback: () => void;
  } = $props();

  // One orange button per screen: "Voice the rest" when it is offered, else the first offer; the others are tonal.
  const primary = $derived(offers.includes('rest') ? 'rest' : offers[0]);
</script>

<section class={PANEL}>
  <p class="preset-tonal-warning rounded-base px-3 py-2" role="status">{cancelledText(voiced, unvoiced)}</p>
  {#if !local}
    <p>{CANCELLED_WORDS.quotaNote}</p>
  {/if}
  <div class="flex flex-wrap gap-2 pt-2">
    {#each offers as mode (mode)}
      <button type="button" class="btn {mode === primary ? 'preset-filled-primary-500' : 'preset-tonal'} {FOCUS_RING}" onclick={() => onoffer(mode)}>{mode === 'rest' ? CANCELLED_WORDS.rest : CANCELLED_WORDS.restart}</button>
    {/each}
    <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={onback}>{CANCELLED_WORDS.back}</button>
  </div>
</section>
