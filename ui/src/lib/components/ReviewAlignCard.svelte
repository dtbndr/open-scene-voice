<script lang="ts">
  // The Review line-timing card (WS58 slice F): one compact status row in every state. Running: why it runs, a quiet progress bar
  // and Cancel. Done: a check line and quiet "Re-time locally" (free, runs at once, only when the aligner is installed and something would be listened to) and "Re-time with OpenRouter…" that opens the paid confirmation (the aligner choice
  // and the estimate live in that dialog, not here). Stale or not checked: a line naming the scenes and "Time lines". Failed,
  // busy and unverified keep their sentences and buttons. Every button is tonal: Review's one filled orange primary is elsewhere.
  // The logic lives in `ReviewAlign`; the page renders the key popup and the confirmation around this card.
  import CircleCheck from '@lucide/svelte/icons/circle-check';
  import { Progress } from '@skeletonlabs/skeleton-svelte';
  import KeysDialog from '$lib/components/KeysDialog.svelte';
  import { localChecking, showLocalRetime } from '$lib/align/rules';
  import type { ReviewAlign } from '$lib/align/review-align.svelte';
  import { ALIGN_WORDS, checkedLine, reasonLine, statusLine } from '$lib/align/words';
  import type { ProjectDetail } from '$lib/api/types';
  import { PACK_WORDS } from '$lib/pack/words';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';

  let { align, detail }: { align: ReviewAlign; detail: ProjectDetail } = $props();
  let keysOpen = $state(false);

  const fresh = $derived(detail.line_markers?.state === 'fresh');
  const checking = $derived(localChecking(detail));
  const localRetime = $derived(showLocalRetime(detail));
  const idle = $derived(!align.running && !align.foreignBusy);
  const counts = $derived(align.counts);
  const reason = $derived(reasonLine(align.retiming));
</script>

{#if detail.can?.align === true}
  <section class="{PANEL} space-y-2" aria-label={ALIGN_WORDS.title}>
    <h2 class="h6">{ALIGN_WORDS.title}</h2>
    {#if align.running}
      <p role="status">{reason}</p>
      <Progress value={counts?.done ?? null} max={Math.max(counts?.total ?? 1, 1)}>
        <Progress.Track class="bg-surface-400-600" aria-label={reason}>
          <Progress.Range />
        </Progress.Track>
      </Progress>
      <div class="flex flex-wrap items-center justify-between gap-2">
        {#if counts}<p class="text-sm opacity-80">{counts.done} of {counts.total} scenes</p>{/if}
        <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => align.cancel()} disabled={align.cancelling}>{PACK_WORDS.cancel}</button>
      </div>
    {:else}
      <div class="flex flex-wrap items-center justify-between gap-2">
        {#if align.failure}
          <div>
            <p><strong>{align.failure.heading}</strong></p>
            <p class="text-error-950-50" role="alert">{align.failure.text}</p>
          </div>
        {:else if align.unverified}
          <p role="status">{ALIGN_WORDS.unverified}</p>
        {:else if fresh}
          <p role="status" class="flex items-center gap-2">
            <CircleCheck size={20} class="text-success-800-200 shrink-0" aria-hidden="true" />{checkedLine(detail.script.scenes.length)}
          </p>
        {:else if checking}
          <p role="status">{ALIGN_WORDS.checking}</p>
        {:else}
          <p role="status">{statusLine(detail.line_markers)}</p>
        {/if}
        <div class="flex flex-wrap gap-2">
          {#if align.failure}
            {#each align.failure.buttons as button (button)}
              {#if button === 'tryAgain'}
                <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => align.start()} disabled={checking}>{PACK_WORDS.tryAgain}</button>
              {:else if button === 'checkDetails'}
                <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => (keysOpen = true)}>{PACK_WORDS.checkDetails}</button>
              {:else}
                <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => align.back()}>{PACK_WORDS.back}</button>
              {/if}
            {/each}
          {:else if align.unverified}
            <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => align.start()} disabled={checking}>{PACK_WORDS.tryAgain}</button>
            <button type="button" class="btn btn-sm hover:preset-tonal {FOCUS_RING}" onclick={() => align.retime()} disabled={align.foreignBusy}>{ALIGN_WORDS.retime}</button>
          {:else if idle && fresh}
            {#if localRetime}
              <button type="button" class="btn btn-sm hover:preset-tonal {FOCUS_RING}" onclick={() => align.retimeLocal()}>{ALIGN_WORDS.retimeLocal}</button>
            {/if}
            <button type="button" class="btn btn-sm hover:preset-tonal {FOCUS_RING}" onclick={() => align.retime()}>{ALIGN_WORDS.retime}</button>
          {:else if idle}
            <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => align.start()} disabled={checking}>{ALIGN_WORDS.alignButton}</button>
          {/if}
        </div>
      </div>
      {#if align.notice}<p role="status">{align.notice}</p>{/if}
      {#if align.foreignBusy}<p role="status">{ALIGN_WORDS.busy}</p>{/if}
    {/if}
  </section>
  <KeysDialog bind:open={keysOpen} provider="openrouter" />
{/if}
