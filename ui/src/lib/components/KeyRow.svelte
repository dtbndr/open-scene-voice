<script lang="ts">
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import type { KeyName } from '$lib/api/types';
  import type { KeysModel } from '$lib/keys.svelte';
  import { saveKeyWithCallback } from '$lib/onboarding';
  import { KEY_FIELDS, PANEL } from '$lib/shell/surfaces';
  import KeyStatus from '$lib/components/KeyStatus.svelte';

  let {
    model,
    name,
    label,
    note = '',
    onsaved,
    primary = true
  }: {
    model: KeysModel;
    name: KeyName;
    label: string;
    note?: string;
    onsaved?: () => void;
    primary?: boolean;
  } = $props();

  const uid = $props.id();
  const field = $derived(model.fields[name]);
  const failure = $derived(model.error?.name === name ? model.error.message : null);
  let justSaved = $state(false);
  let saving = $state(false);
  let removing = $state(false);

  async function save() {
    justSaved = false;
    saving = true;
    try {
      const result = await saveKeyWithCallback(model, name, onsaved);
      justSaved = result.ok && result.saved.length > 0;
    } finally {
      saving = false;
    }
  }

  async function remove() {
    justSaved = false;
    removing = true;
    try {
      await model.remove(name);
    } finally {
      removing = false;
    }
  }
</script>

<section class={PANEL}>
  <header class="flex items-center justify-between gap-4">
    <h2 class="h6">{label}</h2>
    <KeyStatus saved={field.saved} />
  </header>
  {#if note}<p class="text-sm opacity-70">{note}</p>{/if}
  <div class={KEY_FIELDS}>
    <!-- PROPOSED (owner gate): visible "Key" label, replaced the hidden "Paste key"/"Replace key" label in slice D -->
    <label for="{uid}-key">Key</label>
    <input
      id="{uid}-key"
      class="input"
      type="password"
      autocomplete="off"
      spellcheck="false"
      placeholder={field.saved ? 'Replace...' : 'Paste key...'}
      bind:value={field.input}
    />
    <div class="col-start-2 flex items-center gap-2">
      {#if saving}
        <button type="button" class="btn {primary && field.input.trim() !== '' ? 'preset-filled-primary-500' : 'preset-tonal'}" onclick={save} disabled={model.busy || field.input.trim() === ''}>
          <LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />
          Saving...
        </button>
      {:else}
        <button type="button" class="btn {primary && field.input.trim() !== '' ? 'preset-filled-primary-500' : 'preset-tonal'}" onclick={save} disabled={model.busy || field.input.trim() === ''}>Save</button>
      {/if}
      {#if field.saved}
        {#if removing}
          <button type="button" class="btn preset-tonal" onclick={remove} disabled={model.busy}>
            <LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />
            Removing...
          </button>
        {:else}
          <button type="button" class="btn preset-tonal" onclick={remove} disabled={model.busy}>Remove</button>
        {/if}
      {/if}
      <p class="ml-2 text-success-950-50" role="status">{justSaved ? 'Saved.' : ''}</p>
    </div>
    {#if failure}<p class="col-start-2 text-error-950-50" role="alert">{failure}</p>{/if}
  </div>
</section>
