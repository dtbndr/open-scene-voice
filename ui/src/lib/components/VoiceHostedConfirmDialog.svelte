<script lang="ts">
  // Confirmation dialog for hosted ElevenLabs Voice Design and remote save (WS82 slice C1).
  // Initial focus goes to Back; Escape, backdrop click, and Back dismiss without posting.
  import Save from '@lucide/svelte/icons/save';
  import Sparkles from '@lucide/svelte/icons/sparkles';
  import { Dialog, Portal } from '@skeletonlabs/skeleton-svelte';
  import {
    DIALOG_ACTIONS,
    DIALOG_BACKDROP,
    DIALOG_PANEL,
    DIALOG_POSITIONER,
    DIALOG_TITLE,
    FOCUS_RING
  } from '$lib/shell/surfaces';
  import type {
    VoiceDesignConfirmSnapshot,
    VoiceSaveRemoteConfirmSnapshot
  } from '$lib/voices/controller.svelte';

  let {
    designConfirm = null,
    saveRemoteConfirm = null,
    onconfirmDesign,
    ondismissDesign,
    onconfirmSaveRemote,
    ondismissSaveRemote
  }: {
    designConfirm: VoiceDesignConfirmSnapshot | null;
    saveRemoteConfirm: VoiceSaveRemoteConfirmSnapshot | null;
    onconfirmDesign: () => void;
    ondismissDesign: () => void;
    onconfirmSaveRemote: () => void;
    ondismissSaveRemote: () => void;
  } = $props();

  let designBack = $state<HTMLButtonElement>();
  let saveBack = $state<HTMLButtonElement>();
  const designOpen = $derived(designConfirm !== null);
  const saveOpen = $derived(saveRemoteConfirm !== null);
</script>

<Dialog
  open={designOpen}
  initialFocusEl={() => designBack ?? null}
  onOpenChange={(details) => {
    if (!details.open && designOpen) ondismissDesign();
  }}
>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>Generate ElevenLabs voice previews?</Dialog.Title>
        <Dialog.Description class="space-y-2">
          <span class="block">
            SceneVoice will send your voice description to ElevenLabs to generate preview clips. This uses your ElevenLabs account credits.
          </span>
          {#if designConfirm}
            <span class="bg-surface-100-900 block rounded-base px-3 py-2 text-sm">
              {designConfirm.prompt}
            </span>
          {/if}
        </Dialog.Description>
        <div class={DIALOG_ACTIONS}>
          <button
            type="button"
            class="btn preset-tonal {FOCUS_RING}"
            bind:this={designBack}
            onclick={ondismissDesign}
          >Back</button>
          <button
            type="button"
            class="btn preset-filled-primary-500 {FOCUS_RING}"
            onclick={onconfirmDesign}
          ><Sparkles size={16} aria-hidden="true" />Generate previews</button>
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>

<Dialog
  open={saveOpen}
  initialFocusEl={() => saveBack ?? null}
  onOpenChange={(details) => {
    if (!details.open && saveOpen) ondismissSaveRemote();
  }}
>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>Save voice to ElevenLabs account?</Dialog.Title>
        <Dialog.Description class="space-y-2">
          {#if saveRemoteConfirm}
            <span class="block">
              Save <strong>{saveRemoteConfirm.name ?? saveRemoteConfirm.slug}</strong> (<code class="text-sm">{saveRemoteConfirm.slug}</code>) locally and create it in your ElevenLabs Voice Library?
            </span>
          {/if}
          <span class="block text-sm opacity-80">
            This uses 1 custom voice slot on your ElevenLabs account and keeps the generated preview transcript.
          </span>
        </Dialog.Description>
        <div class={DIALOG_ACTIONS}>
          <button
            type="button"
            class="btn preset-tonal {FOCUS_RING}"
            bind:this={saveBack}
            onclick={ondismissSaveRemote}
          >Back</button>
          <button
            type="button"
            class="btn preset-filled-primary-500 {FOCUS_RING}"
            onclick={onconfirmSaveRemote}
          ><Save size={16} aria-hidden="true" />Save to ElevenLabs</button>
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>
