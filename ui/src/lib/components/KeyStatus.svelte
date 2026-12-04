<script lang="ts">
  // A key card's status badge (WS57 slice D): "Saved" with a tick, or "Not added". Words unchanged from the old plain text.
  import Check from '@lucide/svelte/icons/check';

  let { saved }: { saved: boolean } = $props();
</script>

{#if saved}
  <span class="badge preset-tonal-success"><Check aria-hidden="true" />Saved</span>
{:else}
  <span class="badge preset-outlined-surface-300-700">Not added</span>
{/if}
