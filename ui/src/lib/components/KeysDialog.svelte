<script lang="ts">
  // The Keys dialog opened from a failure view: the failed provider's key row on a fresh `KeysModel`. Saving a key is
  // `model.save` inside KeyRow and nothing else here: it never starts or posts a job, and "Try again" stays
  // the failure view's own button. Every close path (Escape, outside click, Close) only clears `open`.
  import { Dialog, Portal } from '@skeletonlabs/skeleton-svelte';
  import KeyRow from '$lib/components/KeyRow.svelte';
  import LoadingState from '$lib/components/LoadingState.svelte';
  import { ELEVENLABS_KEY_SCOPE_NOTE, KEY_LABELS, KeysModel } from '$lib/keys.svelte';
  import { DIALOG_ACTIONS, DIALOG_BACKDROP, DIALOG_PANEL, DIALOG_POSITIONER, DIALOG_TITLE } from '$lib/shell/surfaces';

  let { open = $bindable(false), provider }: { open: boolean; provider: 'openrouter' | 'deepgram' | 'elevenlabs' } = $props();

  let model = $state<KeysModel | null>(null);

  // A fresh model per opening: typed text from an earlier opening is not kept, and the saved marks are read anew.
  $effect(() => {
    if (!open) return;
    const fresh = new KeysModel();
    model = fresh;
    fresh.load();
  });
</script>

<Dialog {open} onOpenChange={(details) => (open = details.open)}>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>Keys</Dialog.Title>
        <Dialog.Description>Your keys stay on this computer. SceneVoice never shows a saved key back.</Dialog.Description>
        {#if model?.loadError}
          <p class="text-error-950-50" role="alert">{model.loadError}</p>
        {:else if !model || !model.loaded}
          <LoadingState compact />
        {:else if provider === 'elevenlabs'}
          <KeyRow {model} name="ELEVENLABS_API_KEY" label={KEY_LABELS.ELEVENLABS_API_KEY} note={ELEVENLABS_KEY_SCOPE_NOTE} />
        {:else if provider === 'deepgram'}
          <KeyRow {model} name="DEEPGRAM_API_KEY" label={KEY_LABELS.DEEPGRAM_API_KEY} />
        {:else}
          <KeyRow {model} name="OPENROUTER_API_KEY" label={KEY_LABELS.OPENROUTER_API_KEY} />
        {/if}
        <div class={DIALOG_ACTIONS}>
          <Dialog.CloseTrigger class="btn preset-tonal">Close</Dialog.CloseTrigger>
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>
