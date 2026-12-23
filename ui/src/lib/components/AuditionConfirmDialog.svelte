<script lang="ts">
  // Confirmation dialog for one hosted voice audition. Follows VoiceConfirmDialog strictly:
  // initial focus goes to Back, and Escape / backdrop / Back all dismiss without posting.
  import Play from '@lucide/svelte/icons/play';
  import { Dialog, Portal } from '@skeletonlabs/skeleton-svelte';
  import type { Catalog } from '$lib/api/types';
  import { AUDITION_WORDS, auditionConfirmSummary } from '$lib/audition/sample';
  import { modelLabel } from '$lib/voice/flow';
  import { markupWarningLines } from '$lib/voice/markup';
  import { DIALOG_ACTIONS, DIALOG_BACKDROP, DIALOG_PANEL, DIALOG_POSITIONER, DIALOG_TITLE, FOCUS_RING } from '$lib/shell/surfaces';

  let {
    open,
    characters,
    model,
    catalog = null,
    unsupportedTags = [],
    pauseRequests = 1,
    onconfirm,
    ondismiss
  }: {
    open: boolean;
    characters: number;
    model: string;
    catalog?: Catalog | null;
    unsupportedTags?: readonly string[];
    pauseRequests?: number;
    onconfirm: () => void;
    ondismiss: () => void;
  } = $props();

  let back = $state<HTMLButtonElement>();
  const warningLines = $derived(
    markupWarningLines(
      {
        unsupportedTags,
        pauseSplit: pauseRequests > 1 ? { scenes: 1, requests: pauseRequests } : null
      },
      {
        modelName: model ? modelLabel(catalog, model, true) : undefined,
        singleScene: true
      }
    )
  );
</script>

<Dialog {open} initialFocusEl={() => back ?? null} onOpenChange={(details) => { if (!details.open && open) ondismiss(); }}>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>{AUDITION_WORDS.confirmTitle}</Dialog.Title>
        <Dialog.Description class="space-y-3">
          <span class="block">{auditionConfirmSummary(characters, model, catalog)}</span>
          <span class="block">{AUDITION_WORDS.confirmQuota}</span>
        </Dialog.Description>
        {#if warningLines.length > 0}
          <div class="preset-tonal-warning rounded-base px-3 py-2 space-y-1 text-sm" role="status">
            {#each warningLines as line (line)}
              <p>{line}</p>
            {/each}
          </div>
        {/if}
        <div class={DIALOG_ACTIONS}>
          <button type="button" class="btn preset-tonal {FOCUS_RING}" bind:this={back} onclick={ondismiss}>{AUDITION_WORDS.back}</button>
          <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" onclick={onconfirm}>
            <Play size={16} aria-hidden="true" />{AUDITION_WORDS.playSample}
          </button>
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>
