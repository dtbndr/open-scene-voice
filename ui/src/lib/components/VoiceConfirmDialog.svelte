<script lang="ts">
  import Mic from '@lucide/svelte/icons/mic';
  // The confirmation for one paid voicing job. The page opens it by phase; only its own confirm button posts.
  // All strings are in CONFIRM_WORDS (proposed wording).
  import { Dialog, Portal } from '@skeletonlabs/skeleton-svelte';
  import type { Snapshot } from '$lib/api/confirm';
  import type { Catalog } from '$lib/api/types';
  import { CONFIRM_WORDS, confirmNote, confirmSummary, modelLabel, voiceButton } from '$lib/voice/flow';
  import { markupWarningLines, type MarkupWarnings } from '$lib/voice/markup';
  import { DIALOG_ACTIONS, DIALOG_BACKDROP, DIALOG_PANEL, DIALOG_POSITIONER, DIALOG_TITLE, FOCUS_RING } from '$lib/shell/surfaces';

  let {
    open,
    snapshot,
    catalog = null,
    local = false,
    markupWarnings,
    onconfirm,
    ondismiss
  }: {
    open: boolean;
    snapshot: Snapshot | null;
    catalog?: Catalog | null;
    local?: boolean;
    markupWarnings?: MarkupWarnings | null;
    onconfirm: () => void;
    ondismiss: () => void;
  } = $props();
  let back = $state<HTMLButtonElement>();
  const scenes = $derived(snapshot?.scenes ?? 0);
  const warningLines = $derived(
    markupWarningLines(markupWarnings ?? snapshot?.markupWarnings ?? null, {
      modelName: snapshot?.model ? modelLabel(catalog, snapshot.model, true) : undefined
    })
  );
</script>

<!-- `open` is controlled by the page phase. Escape, a click outside and Back all end in `ondismiss`; nothing but the confirm
     button posts. First focus goes to Back, never to the paying button. -->
<Dialog {open} initialFocusEl={() => back ?? null} onOpenChange={(details) => { if (!details.open && open) ondismiss(); }}>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>{CONFIRM_WORDS.title}</Dialog.Title>
        <Dialog.Description class="space-y-3">
          {#if snapshot}
            <span class="block">{confirmSummary(scenes, snapshot.characters ?? 0, snapshot.model, catalog)}</span>
          {/if}
          <span class="block">{confirmNote(local, snapshot?.model)}</span>
        </Dialog.Description>
        {#if warningLines.length > 0}
          <div class="preset-tonal-warning rounded-base px-3 py-2 space-y-1 text-sm" role="status">
            {#each warningLines as line (line)}
              <p>{line}</p>
            {/each}
          </div>
        {/if}
        <div class={DIALOG_ACTIONS}>
          <button type="button" class="btn preset-tonal {FOCUS_RING}" bind:this={back} onclick={ondismiss}>{CONFIRM_WORDS.back}</button>
          <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" onclick={onconfirm} disabled={snapshot === null}><Mic size={16} aria-hidden="true" />{voiceButton(scenes)}</button>
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>
