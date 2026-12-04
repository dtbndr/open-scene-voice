<script lang="ts">
  import PageHeader from '$lib/components/PageHeader.svelte';
  import Pause from '@lucide/svelte/icons/pause';
  import Play from '@lucide/svelte/icons/play';
  // Screen 6 running view: "K of N scenes" from the job JSON, one row per scene (done, voicing, waiting) with a play/pause button
  // for a voiced one, Cancel for an own run. No durations (dropped on purpose). All strings are in PROGRESS_WORDS (proposed).
  import { Progress } from '@skeletonlabs/skeleton-svelte';
  import { audioUrl } from '$lib/api/client';
  import { player } from '$lib/player.svelte';
  import { PROGRESS_WORDS, type RowStatus } from '$lib/voice/flow';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';

  let {
    projectId,
    done,
    total,
    rows,
    canCancel,
    cancelling,
    oncancel,
    local = false
  }: {
    projectId: string;
    done: number;
    total: number;
    rows: { ordinal: number; status: RowStatus }[];
    canCancel: boolean;
    cancelling: boolean;
    oncancel: () => void;
    /** The run is free (a local voice): no quota sentence. Judged by the run's own model. */
    local?: boolean;
  } = $props();

  // One scene plays at a time (the shared player); the same button pauses it. Voice never plays on to the next scene.
  function toggle(ordinal: number): void {
    try {
      player.toggle(ordinal, audioUrl(projectId, ordinal));
    } catch {
      // not a playable project id: nothing to play
    }
  }
  $effect(() => () => player.stop());
</script>

<PageHeader title={PROGRESS_WORDS.title}>
  {#snippet actions()}
    {#if canCancel}
      <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={oncancel} disabled={cancelling}>{cancelling ? PROGRESS_WORDS.stopping : PROGRESS_WORDS.cancel}</button>
    {/if}
  {/snippet}
</PageHeader>
<section class={PANEL}>
  {#if canCancel && !local}
    <p class="opacity-80">{PROGRESS_WORDS.cancelNote}</p>
  {/if}
  <Progress value={done} max={Math.max(total, 1)}>
    <Progress.Track class="bg-surface-400-600" aria-label={PROGRESS_WORDS.title}>
      <Progress.Range />
    </Progress.Track>
  </Progress>
  <p>{done} of {total} scenes</p>
  <ul class="divide-y divide-surface-200-800">
    {#each rows as row (row.ordinal)}
      <li class="flex min-h-11 items-center justify-between gap-3 py-1">
        <span>{row.ordinal} {PROGRESS_WORDS[row.status]}</span>
        {#if row.status === 'done'}
          <button type="button" class="btn btn-sm preset-tonal {FOCUS_RING}" onclick={() => toggle(row.ordinal)}>
            {#if player.ordinal === row.ordinal && player.playing}<Pause size={16} aria-hidden="true" />{PROGRESS_WORDS.pause}{:else}<Play size={16} aria-hidden="true" />{PROGRESS_WORDS.play}{/if} {row.ordinal}
          </button>
        {/if}
      </li>
    {/each}
  </ul>
</section>
<p class="mt-4 opacity-70">{PROGRESS_WORDS.keepOpen}</p>
