<script lang="ts">
  // The one-scene redo confirmation: the replace sentence and the recorded settings, read-only. Only its confirm button posts.
  import { Dialog, Portal } from '@skeletonlabs/skeleton-svelte';
  import type { Snapshot } from '$lib/api/confirm';
  import type { AudioSettings, Catalog } from '$lib/api/types';
  import { DIALOG_ACTIONS, DIALOG_BACKDROP, DIALOG_PANEL, DIALOG_POSITIONER, DIALOG_TITLE, FOCUS_RING } from '$lib/shell/surfaces';
  import { REVIEW_WORDS, replaceLine, runWords, settingsLine } from '$lib/voice/review';

  let {
    open,
    snapshot,
    settings,
    catalog,
    onconfirm,
    ondismiss
  }: { open: boolean; snapshot: Snapshot | null; settings: AudioSettings | null | undefined; catalog: Catalog | null; onconfirm: () => void; ondismiss: () => void } = $props();
  let back = $state<HTMLButtonElement>();
  const quota = $derived(runWords(catalog, snapshot?.model).confirmQuota);
</script>

<!-- `open` is controlled by the page. Escape, a click outside and Back all end in `ondismiss`; nothing but the confirm
     button posts. First focus goes to Back, never to the paying button. -->
<Dialog {open} initialFocusEl={() => back ?? null} onOpenChange={(details) => { if (!details.open && open) ondismiss(); }}>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>{REVIEW_WORDS.confirmTitle}</Dialog.Title>
        <Dialog.Description class="space-y-3">
          {#if snapshot?.scene}
            <span class="block">{replaceLine(snapshot.scene)}</span>
          {/if}
          <span class="block">{settingsLine(settings)}</span>
          {#if settings?.language}<span class="block">Language: {settings.language}</span>{/if}
          {#if settings?.instruction}<span class="block">Delivery style: {settings.instruction}</span>{/if}
          {#if quota}<span class="block">{quota}</span>{/if}
        </Dialog.Description>
        <div class={DIALOG_ACTIONS}>
          <button type="button" class="btn preset-tonal {FOCUS_RING}" bind:this={back} onclick={ondismiss}>{REVIEW_WORDS.back}</button>
          <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" onclick={onconfirm} disabled={snapshot === null}>{REVIEW_WORDS.confirm}</button>
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>
