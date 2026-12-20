<script lang="ts">
  // Confirmation dialogs for Saved Voices ElevenLabs Upload and Unlink actions (WS82 slice C2).
  // Initial focus goes to Cancel; Escape, backdrop click, and Cancel dismiss without posting.
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import Unlink from '@lucide/svelte/icons/unlink';
  import Upload from '@lucide/svelte/icons/upload';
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
  import type { HostedVoiceFailureView } from '$lib/voices/hosted';

  let {
    uploadTarget = null,
    removeBackgroundNoise = false,
    uploading = false,
    uploadError = null,
    uploadFailureView = null,
    onRemoveBackgroundNoiseChange,
    onconfirmUpload,
    oncancelUpload,
    unlinkTarget = null,
    unlinkDeleteRemote = false,
    unlinking = false,
    checkingKeys = false,
    unlinkError = null,
    unlinkFailureView = null,
    onUnlinkDeleteRemoteChange,
    onconfirmUnlink,
    oncancelUnlink,
    oncheckDetails
  }: {
    uploadTarget?: VoiceRecord | null;
    removeBackgroundNoise?: boolean;
    uploading?: boolean;
    uploadError?: string | null;
    uploadFailureView?: HostedVoiceFailureView | null;
    onRemoveBackgroundNoiseChange?: (next: boolean) => void;
    onconfirmUpload?: () => void;
    oncancelUpload?: () => void;
    unlinkTarget?: VoiceRecord | null;
    unlinkDeleteRemote?: boolean;
    unlinking?: boolean;
    checkingKeys?: boolean;
    unlinkError?: string | null;
    unlinkFailureView?: HostedVoiceFailureView | null;
    onUnlinkDeleteRemoteChange?: (next: boolean) => void;
    onconfirmUnlink?: () => void;
    oncancelUnlink?: () => void;
    oncheckDetails?: () => void;
  } = $props();

  let uploadCancelBtn = $state<HTMLButtonElement>();
  let unlinkCancelBtn = $state<HTMLButtonElement>();
  const uploadOpen = $derived(uploadTarget !== null);
  const unlinkOpen = $derived(unlinkTarget !== null);
</script>

<Dialog
  open={uploadOpen}
  initialFocusEl={() => uploadCancelBtn ?? null}
  onOpenChange={(details) => {
    if (!details.open && uploadOpen) oncancelUpload?.();
  }}
>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>Upload voice to ElevenLabs?</Dialog.Title>
        <Dialog.Description class="space-y-2">
          {#if uploadTarget}
            <span class="block">
              Upload <strong>{uploadTarget.name}</strong> (<code class="text-sm">{uploadTarget.slug}</code>) to your ElevenLabs Voice Library using Instant Voice Cloning?
            </span>
          {/if}
          <span class="block text-sm opacity-80">
            This sends your local reference audio to ElevenLabs and uses 1 custom voice slot on your account.
          </span>
        </Dialog.Description>

        <label class="flex items-center gap-2 text-sm cursor-pointer">
          <input
            id="voice-upload-remove-bg"
            type="checkbox"
            class="checkbox"
            checked={removeBackgroundNoise}
            onchange={(e) => onRemoveBackgroundNoiseChange?.(e.currentTarget.checked)}
            disabled={uploading}
          />
          <span>Remove background noise</span>
        </label>

        {#if uploadFailureView}
          <div class="preset-tonal-error rounded-base space-y-2 px-3 py-2 text-sm" role="alert">
            <p>{uploadFailureView.text}</p>
            {#if uploadFailureView.showCheckDetails}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => oncheckDetails?.()}
              >Check my details</button>
            {/if}
          </div>
        {:else if uploadError}
          <p class="text-sm text-error-950-50" role="alert">{uploadError}</p>
        {/if}

        <div class={DIALOG_ACTIONS}>
          <button
            type="button"
            class="btn preset-tonal {FOCUS_RING}"
            bind:this={uploadCancelBtn}
            onclick={() => oncancelUpload?.()}
            disabled={uploading}
          >Cancel</button>
          {#if uploading}
            <button
              type="button"
              class="btn preset-filled-primary-500 {FOCUS_RING}"
              disabled
            ><LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Uploading...</button>
          {:else}
            <button
              type="button"
              class="btn preset-filled-primary-500 {FOCUS_RING}"
              onclick={() => onconfirmUpload?.()}
              disabled={uploadTarget === null}
            ><Upload size={16} aria-hidden="true" />Upload to ElevenLabs</button>
          {/if}
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>

<Dialog
  open={unlinkOpen}
  initialFocusEl={() => unlinkCancelBtn ?? null}
  onOpenChange={(details) => {
    if (!details.open && unlinkOpen) oncancelUnlink?.();
  }}
>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>Unlink ElevenLabs voice?</Dialog.Title>
        <Dialog.Description class="space-y-2">
          {#if unlinkTarget}
            <span class="block">
              Unlink <strong>{unlinkTarget.name}</strong> (<code class="text-sm">{unlinkTarget.slug}</code>) from ElevenLabs?
            </span>
            {#if unlinkTarget.elevenlabs}
              <span class="block text-sm opacity-80">
                Linked ElevenLabs voice ID: <code class="text-xs">{unlinkTarget.elevenlabs.voice_id}</code>
              </span>
            {/if}
          {/if}
          <span class="block text-sm opacity-80">
            Your local reference audio stays in your Voice Library.
          </span>
        </Dialog.Description>

        <label class="flex items-center gap-2 text-sm cursor-pointer">
          <input
            id="voice-unlink-delete-remote"
            type="checkbox"
            class="checkbox"
            checked={unlinkDeleteRemote}
            onchange={(e) => onUnlinkDeleteRemoteChange?.(e.currentTarget.checked)}
            disabled={unlinking || checkingKeys}
          />
          <span>Also delete from ElevenLabs account</span>
        </label>

        {#if unlinkFailureView}
          <div class="preset-tonal-error rounded-base space-y-2 px-3 py-2 text-sm" role="alert">
            <p>{unlinkFailureView.text}</p>
            {#if unlinkFailureView.showCheckDetails}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => oncheckDetails?.()}
              >Check my details</button>
            {/if}
          </div>
        {:else if unlinkError}
          <p class="text-sm text-error-950-50" role="alert">{unlinkError}</p>
        {/if}

        <div class={DIALOG_ACTIONS}>
          <button
            type="button"
            class="btn preset-tonal {FOCUS_RING}"
            bind:this={unlinkCancelBtn}
            onclick={() => oncancelUnlink?.()}
            disabled={unlinking || checkingKeys}
          >Cancel</button>
          {#if unlinking}
            <button
              type="button"
              class="btn preset-filled-primary-500 {FOCUS_RING}"
              disabled
            ><LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Unlinking...</button>
          {:else if checkingKeys}
            <button
              type="button"
              class="btn preset-filled-primary-500 {FOCUS_RING}"
              disabled
            ><LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Checking key...</button>
          {:else if unlinkDeleteRemote}
            <button
              type="button"
              class="btn preset-filled-error-500 {FOCUS_RING}"
              onclick={() => onconfirmUnlink?.()}
              disabled={unlinkTarget === null}
            ><Unlink size={16} aria-hidden="true" />Unlink and delete</button>
          {:else}
            <button
              type="button"
              class="btn preset-filled-primary-500 {FOCUS_RING}"
              onclick={() => onconfirmUnlink?.()}
              disabled={unlinkTarget === null}
            ><Unlink size={16} aria-hidden="true" />Unlink ElevenLabs</button>
          {/if}
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>
