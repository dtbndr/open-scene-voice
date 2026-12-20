<script lang="ts">
  // Top-level /voices studio workspace body: single-column max-w-3xl layout (WS79 slice C, WS82 C1-C2).
  import KeysDialog from '$lib/components/KeysDialog.svelte';
  import LoadingState from '$lib/components/LoadingState.svelte';
  import MissingKeyPopup from '$lib/components/MissingKeyPopup.svelte';
  import VoiceAddCard from '$lib/components/VoiceAddCard.svelte';
  import VoiceDeleteDialog from '$lib/components/VoiceDeleteDialog.svelte';
  import VoiceElevenLabsDialog from '$lib/components/VoiceElevenLabsDialog.svelte';
  import VoiceHostedConfirmDialog from '$lib/components/VoiceHostedConfirmDialog.svelte';
  import VoiceLibraryList from '$lib/components/VoiceLibraryList.svelte';
  import type { VoicesController } from '$lib/voices/controller.svelte';

  let { ctl }: { ctl: VoicesController } = $props();
</script>

<div class="max-w-3xl space-y-6">
  {#if ctl.loadError}
    <p class="text-error-950-50" role="alert">{ctl.loadError}</p>
  {:else if ctl.loading && ctl.voices.length === 0 && ctl.design === null}
    <LoadingState label="Loading voices..." />
  {:else}
    <VoiceAddCard {ctl} />
    <VoiceLibraryList {ctl} />
  {/if}
</div>

<VoiceDeleteDialog
  voice={ctl.deleteTarget}
  deleting={ctl.deleting}
  checkingKeys={ctl.checkingKeys}
  deleteRemote={ctl.deleteRemote}
  error={ctl.deleteError}
  failureView={ctl.deleteFailureView}
  onDeleteRemoteChange={(next) => ctl.setDeleteRemote(next)}
  oncheckDetails={() => ctl.openKeysDialog()}
  onconfirm={() => void ctl.confirmDelete()}
  oncancel={() => ctl.cancelDelete()}
/>

<VoiceElevenLabsDialog
  uploadTarget={ctl.uploadElevenLabsTarget}
  removeBackgroundNoise={ctl.uploadRemoveBackgroundNoise}
  uploading={ctl.uploadingElevenLabs}
  uploadError={ctl.uploadElevenLabsError}
  uploadFailureView={ctl.uploadElevenLabsFailureView}
  onRemoveBackgroundNoiseChange={(next) => ctl.setUploadRemoveBackgroundNoise(next)}
  onconfirmUpload={() => void ctl.confirmUploadElevenLabs()}
  oncancelUpload={() => ctl.cancelUploadElevenLabs()}
  unlinkTarget={ctl.unlinkElevenLabsTarget}
  unlinkDeleteRemote={ctl.unlinkDeleteRemote}
  unlinking={ctl.unlinkingElevenLabs}
  checkingKeys={ctl.checkingKeys}
  unlinkError={ctl.unlinkElevenLabsError}
  unlinkFailureView={ctl.unlinkElevenLabsFailureView}
  onUnlinkDeleteRemoteChange={(next) => ctl.setUnlinkDeleteRemote(next)}
  onconfirmUnlink={() => void ctl.confirmUnlinkElevenLabs()}
  oncancelUnlink={() => ctl.cancelUnlinkElevenLabs()}
  oncheckDetails={() => ctl.openKeysDialog()}
/>

<VoiceHostedConfirmDialog
  designConfirm={ctl.designConfirm}
  saveRemoteConfirm={ctl.saveRemoteConfirm}
  onconfirmDesign={() => void ctl.confirmDesign()}
  ondismissDesign={() => ctl.dismissDesignConfirm()}
  onconfirmSaveRemote={() => void ctl.confirmSaveRemote()}
  ondismissSaveRemote={() => ctl.dismissSaveRemoteConfirm()}
/>

{#if ctl.popupMissing.length > 0}
  <MissingKeyPopup
    missing={ctl.popupMissing}
    onsaved={() => ctl.afterKeyPopup()}
    oncancel={() => ctl.dismissKeyPopup()}
  />
{/if}

<KeysDialog bind:open={ctl.keysDialogOpen} provider="elevenlabs" />
