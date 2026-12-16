<script lang="ts">
  // Delete confirmation dialog for a stored Voice Library entry (WS79 slice C).
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import Trash2 from '@lucide/svelte/icons/trash-2';
  import { Dialog, Portal } from '@skeletonlabs/skeleton-svelte';
  import type { VoiceRecord } from '$lib/api/types';
  import {
    DIALOG_ACTIONS,
    DIALOG_BACKDROP,
    DIALOG_PANEL,
    DIALOG_POSITIONER,
    DIALOG_TITLE,
    FOCUS_RING
  } from '$lib/shell/surfaces';

  let {
    voice,
    deleting = false,
    error = null,
    onconfirm,
    oncancel
  }: {
    voice: VoiceRecord | null;
    deleting?: boolean;
    error?: string | null;
    onconfirm: () => void;
    oncancel: () => void;
  } = $props();

  let cancelBtn = $state<HTMLButtonElement>();
  const open = $derived(voice !== null);
</script>

<Dialog
  {open}
  initialFocusEl={() => cancelBtn ?? null}
  onOpenChange={(details) => {
    if (!details.open && open) oncancel();
  }}
>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>Delete voice?</Dialog.Title>
        <Dialog.Description class="space-y-2">
          {#if voice}
            <span class="block">
              Remove <strong>{voice.name}</strong> (<code class="text-sm">{voice.slug}</code>) and its stored reference audio from your library?
            </span>
          {/if}
          <span class="block text-sm opacity-80">Existing voiced projects keep their rendered audio, but this voice will no longer be selectable.</span>
        </Dialog.Description>
        {#if error}
          <p class="text-sm text-error-950-50" role="alert">{error}</p>
        {/if}
        <div class={DIALOG_ACTIONS}>
          <button
            type="button"
            class="btn preset-tonal {FOCUS_RING}"
            bind:this={cancelBtn}
            onclick={oncancel}
            disabled={deleting}
          >Cancel</button>
          {#if deleting}
            <button
              type="button"
              class="btn preset-filled-error-500 {FOCUS_RING}"
              disabled
            ><LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Deleting...</button>
          {:else}
            <button
              type="button"
              class="btn preset-filled-error-500 {FOCUS_RING}"
              onclick={onconfirm}
              disabled={voice === null}
            ><Trash2 size={16} aria-hidden="true" />Delete voice</button>
          {/if}
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>
