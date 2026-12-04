<script lang="ts">
  import type { KeyName } from '$lib/api/types';
  import type { KeysModel } from '$lib/keys.svelte';
  import { KEY_FIELDS, PANEL } from '$lib/shell/surfaces';
  import KeyStatus from '$lib/components/KeyStatus.svelte';

  let { model, name, label, note = '' }: { model: KeysModel; name: KeyName; label: string; note?: string } = $props();

  const uid = $props.id();
  const field = $derived(model.fields[name]);
  const failure = $derived(model.error?.name === name ? model.error.message : null);
  let justSaved = $state(false);

  async function save() {
    justSaved = false;
    const result = await model.save([name]);
    justSaved = result.ok;
  }

  async function remove() {
    justSaved = false;
    await model.remove(name);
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
      <button type="button" class="btn {field.input.trim() !== '' ? 'preset-filled-primary-500' : 'preset-tonal'}" onclick={save} disabled={model.busy || field.input.trim() === ''}>Save</button>
      {#if field.saved}
        <button type="button" class="btn preset-tonal" onclick={remove} disabled={model.busy}>Remove</button>
      {/if}
      <p class="ml-2 text-success-950-50" role="status">{justSaved ? 'Saved.' : ''}</p>
    </div>
    {#if failure}<p class="col-start-2 text-error-950-50" role="alert">{failure}</p>{/if}
  </div>
</section>
