<script lang="ts">
  import { onMount } from 'svelte';
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import { Dialog, Portal } from '@skeletonlabs/skeleton-svelte';
  import type { KeyName } from '$lib/api/types';
  import LoadingState from '$lib/components/LoadingState.svelte';
  import { afterPartialSave, KeysModel, SEND_ORDER } from '$lib/keys.svelte';
  import { DIALOG_ACTIONS, DIALOG_BACKDROP, DIALOG_PANEL, DIALOG_POSITIONER, DIALOG_TITLE, FOCUS_RING } from '$lib/shell/surfaces';

  /** `missing`: key names to ask for (see `missingKeys`); `onsaved` runs once after every field saved. */
  let {
    missing,
    onsaved,
    oncancel
  }: { missing: KeyName[]; onsaved: () => void | Promise<void>; oncancel: () => void } = $props();

  const model = new KeysModel();
  // The popup exists only while the page's phase is `popup`; `open` is its own, closed on save or cancel.
  let open = $state(true);

  const ordered = $derived(SEND_ORDER.filter((name) => missing.includes(name)));
  // Names the server confirmed during this popup's life; a later try asks for and sends only the rest (item 15).
  let savedNames = $state.raw<KeyName[]>([]);
  const asking = $derived(afterPartialSave(ordered, savedNames).ask);
  const title = $derived(
    ordered.length === 1 && ordered[0] === 'ELEVENLABS_API_KEY'
      ? 'This needs your ElevenLabs key'
      : ordered.length === 1 && ordered[0] === 'OPENROUTER_API_KEY'
        ? 'This needs your OpenRouter key'
        : ordered.length === 1 && ordered[0] === 'DEEPGRAM_API_KEY'
          ? 'This needs your Deepgram key'
          : 'This needs a few more details'
  );
  const LABELS: Record<KeyName, string> = {
    ELEVENLABS_API_KEY: 'ElevenLabs key',
    OPENROUTER_API_KEY: 'OpenRouter key',
    DEEPGRAM_API_KEY: 'Deepgram key'
  };
  const failure = $derived(model.error);
  let finished = false;
  let incomplete = $state(false);

  onMount(() => {
    model.load();
  });

  async function saveAndContinue() {
    if (finished) return;
    incomplete = asking.some((name) => model.fields[name].input.trim() === '');
    if (incomplete) return;
    const result = await model.save(asking);
    // Cancel (or Escape) while the save was in flight: the person walked away, so nothing carries on (no `onsaved`, which
    // may post a job on the free path).
    if (finished) return;
    savedNames = [...savedNames, ...result.saved];
    for (const name of afterPartialSave(asking, result.saved).clear) model.fields[name].input = '';
    if (!result.ok) return;
    finished = true;
    open = false;
    await onsaved();
  }

  // Escape, a click outside and Cancel all land here; once saved or cancelled, later closes do nothing.
  function cancel() {
    if (finished) return;
    finished = true;
    open = false;
    oncancel();
  }
</script>

<Dialog {open} onOpenChange={(details) => { if (!details.open) cancel(); }}>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>{title}</Dialog.Title>
        {#if model.loaded}
          {#each asking as name (name)}
            {@const field = model.fields[name]}
            <div class="grid grid-cols-[8rem_1fr] items-center gap-2">
              <label for={`popup-${name}`}>{LABELS[name]}</label>
              <input
                id={`popup-${name}`}
                class="input"
                type="password"
                autocomplete="off"
                spellcheck="false"
                bind:value={field.input}
              />
            </div>
          {/each}
        {:else if model.loadError}
          <p class="text-error-950-50" role="alert">{model.loadError}</p>
        {:else}
          <LoadingState compact />
        {/if}
        {#if incomplete}
          <p class="text-error-950-50" role="alert">Fill in every field to continue.</p>
        {/if}
        {#if failure}
          <p class="text-error-950-50" role="alert">Not saved: {LABELS[failure.name]}. {failure.message}</p>
        {/if}
        <div class={DIALOG_ACTIONS}>
          <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={cancel}>Cancel</button>
          <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" onclick={saveAndContinue} disabled={!model.loaded || model.busy}>
            {#if model.busy}<LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Saving...{:else}Save and continue{/if}
          </button>
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>
