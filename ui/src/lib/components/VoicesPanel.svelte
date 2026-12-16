<script lang="ts">
  // Top-level /voices studio workspace body: single-column max-w-3xl layout (WS79 slice C).
  import LoadingState from '$lib/components/LoadingState.svelte';
  import VoiceAddCard from '$lib/components/VoiceAddCard.svelte';
  import VoiceDeleteDialog from '$lib/components/VoiceDeleteDialog.svelte';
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
  error={ctl.deleteError}
  onconfirm={() => void ctl.confirmDelete()}
  oncancel={() => ctl.cancelDelete()}
/>
