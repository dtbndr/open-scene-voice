<script lang="ts">
  import ArrowRight from '@lucide/svelte/icons/arrow-right';
  /** The way on to the voice screen; a disabled button until the page says the step is ready. */
  let { id, enabled }: { id: string; enabled: boolean } = $props();
</script>

<p class="mt-4">
  {#if enabled}
    <a class="btn preset-tonal" href={`/projects/${encodeURIComponent(id)}/voice`}>Next: Voice<ArrowRight size={16} aria-hidden="true" /></a>
  {:else}
    <button type="button" class="btn preset-tonal" disabled>Next: Voice<ArrowRight size={16} aria-hidden="true" /></button>
  {/if}
</p>
