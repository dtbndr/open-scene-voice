<script lang="ts">
  // Shared loading indicator (WS76): Skeleton .placeholder shimmer for page loads (delayed 120ms to
  // avoid flashing on fast local navigations), immediate spinner for job-start transitions and dialogs.
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import { PANEL } from '$lib/shell/surfaces';

  let {
    label = 'Loading...',
    compact = false,
    immediate = false
  }: {
    label?: string;
    compact?: boolean;
    immediate?: boolean;
  } = $props();
</script>

{#if compact}
  <div class="flex items-center gap-2.5 py-2 text-sm opacity-75" role="status" aria-busy="true">
    <LoaderCircle size={16} class="animate-spin shrink-0 text-primary-500" aria-hidden="true" />
    <span>{label}</span>
  </div>
{:else if immediate}
  <section class={PANEL} role="status" aria-busy="true">
    <div class="flex items-center gap-2.5 text-sm opacity-80">
      <LoaderCircle size={16} class="animate-spin shrink-0 text-primary-500" aria-hidden="true" />
      <span>{label}</span>
    </div>
  </section>
{:else}
  <div class="loading-reveal space-y-4" role="status" aria-busy="true">
    <div class="flex items-center gap-2.5 text-sm opacity-75">
      <LoaderCircle size={16} class="animate-spin shrink-0 text-primary-500" aria-hidden="true" />
      <span>{label}</span>
    </div>
    <div class="{PANEL} space-y-3" aria-hidden="true">
      <div class="placeholder h-5 w-1/3 animate-pulse"></div>
      <div class="placeholder h-4 w-2/3 animate-pulse"></div>
      <div class="placeholder h-4 w-1/2 animate-pulse"></div>
    </div>
  </div>
{/if}
