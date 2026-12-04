<script lang="ts">
  // The shared page header (WS57 slice C): the title, an optional small aside beside it, an optional subtitle and the
  // page's actions on the right. Spacing comes from here, so pages do not pad their own titles.
  import type { Snippet } from 'svelte';

  let { title, aside, subtitle, actions }: { title: string; aside?: string; subtitle?: string; actions?: Snippet } = $props();
</script>

<header class="mb-6 flex flex-wrap items-end justify-between gap-4">
  <div class="min-w-0 space-y-1">
    <h1 class="h3">{title}{#if aside}<span class="ml-3 text-base font-normal opacity-70">{aside}</span>{/if}</h1>
    {#if subtitle}
      <p class="opacity-80">{subtitle}</p>
    {/if}
  </div>
  {#if actions}
    <div class="flex flex-wrap items-center gap-3">{@render actions()}</div>
  {/if}
</header>
