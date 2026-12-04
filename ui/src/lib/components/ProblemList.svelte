<script lang="ts">
  import type { CheckView } from '$lib/script/script.svelte';

  let {
    check,
    checkError,
    checking,
    empty,
    onShowLine
  }: {
    check: CheckView;
    checkError: string | null;
    checking: boolean;
    empty: boolean;
    onShowLine: (line: number) => void;
  } = $props();
</script>

{#if !empty}
  <section class="space-y-2" aria-label="Problems">
    {#if checkError}
      <p class="text-error-950-50" role="alert">{checkError}</p>
    {:else if check && !check.ok}
      <p class="text-error-950-50">
        <strong>Line {check.problem.line}:</strong>
        {check.problem.message}
      </p>
      <p class="flex items-baseline gap-4">
        <button type="button" class="btn btn-sm preset-tonal" onclick={() => onShowLine(check.problem.line)}>Show line {check.problem.line}</button>
        <a class="underline text-primary-950-50" href="/guide" target="_blank" rel="noopener">Script guide</a>
      </p>
      <p class="opacity-70">1 problem to fix.</p>
    {:else if check}
      <p class="opacity-70">No problems found. {check.scenes} {check.scenes === 1 ? 'scene' : 'scenes'}.</p>
    {:else if checking}
      <p class="opacity-70">Checking...</p>
    {/if}
  </section>
{/if}
