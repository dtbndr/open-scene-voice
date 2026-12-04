<script lang="ts">
  // The Keys dialog opened from a failure view: the failed provider's key row(s) on a fresh `KeysModel`. Saving a key is
  // `model.save` inside GoogleKeys and KeyRow and nothing else here: it never starts or posts a job, and "Try again" stays
  // the failure view's own button. Every close path (Escape, outside click, Close) only clears `open`.
  import { Dialog, Portal } from '@skeletonlabs/skeleton-svelte';
  import GoogleKeys from '$lib/components/GoogleKeys.svelte';
  import KeyRow from '$lib/components/KeyRow.svelte';
  import { KeysModel } from '$lib/keys.svelte';
  import { DIALOG_ACTIONS, DIALOG_BACKDROP, DIALOG_PANEL, DIALOG_POSITIONER, DIALOG_TITLE } from '$lib/shell/surfaces';

  let { open = $bindable(false), provider }: { open: boolean; provider: 'google' | 'elevenlabs' | 'openrouter' } = $props();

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
          <p>Loading...</p>
        {:else if provider === 'google'}
          <GoogleKeys {model} />
        {:else if provider === 'elevenlabs'}
          <KeyRow {model} name="ELEVENLABS_API_KEY" label="ElevenLabs voices" />
        {:else}
          <KeyRow {model} name="OPENROUTER_API_KEY" label="OpenRouter (line timing)" />
        {/if}
        <div class={DIALOG_ACTIONS}>
          <Dialog.CloseTrigger class="btn preset-tonal">Close</Dialog.CloseTrigger>
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>
