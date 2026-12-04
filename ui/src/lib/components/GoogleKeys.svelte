<script lang="ts">
  // The Google Cloud section (key, project ID, region), shared by the Keys page and the Keys dialog. The one save path
  // is `model.save`; nothing else runs on save.
  import type { KeyName } from '$lib/api/types';
  import type { KeysModel } from '$lib/keys.svelte';
  import { KEY_FIELDS, PANEL } from '$lib/shell/surfaces';
  import KeyStatus from '$lib/components/KeyStatus.svelte';

  let { model }: { model: KeysModel } = $props();

  const uid = $props.id();
  const key = $derived(model.fields.VERTEX_AUTHORIZATION_KEY);
  const project = $derived(model.fields.GOOGLE_CLOUD_PROJECT);
  const region = $derived(model.fields.GOOGLE_CLOUD_LOCATION);

  const GOOGLE_LABELS: Record<string, string> = {
    VERTEX_AUTHORIZATION_KEY: 'the key',
    GOOGLE_CLOUD_PROJECT: 'the project ID',
    GOOGLE_CLOUD_LOCATION: 'the region'
  };
  const googleMissing = $derived(
    (['VERTEX_AUTHORIZATION_KEY', 'GOOGLE_CLOUD_PROJECT', 'GOOGLE_CLOUD_LOCATION'] as KeyName[]).filter(
      (name) => !model.fields[name].saved
    )
  );
  const googleNames = $derived(model.googleNames());
  const googleFailure = $derived(model.error && model.error.name in GOOGLE_LABELS ? model.error : null);
  let googleSaved = $state(false);

  async function saveGoogle() {
    googleSaved = false;
    const result = await model.save(model.googleNames());
    googleSaved = result.ok;
  }

  function listNames(names: string[]): string {
    return names.map((name) => GOOGLE_LABELS[name]).join(', ');
  }
</script>

<section class={PANEL}>
  <header class="flex items-center justify-between gap-4">
    <h2 class="h6">Google Cloud (Gemini voices)</h2>
    <KeyStatus saved={googleMissing.length === 0} />
  </header>
  {#if googleMissing.length > 0 && googleMissing.length < 3}
    <p class="text-sm opacity-70">Missing: {listNames(googleMissing)}.</p>
  {/if}
  <div class={KEY_FIELDS}>
    <label for="{uid}-key">Key</label>
    <input
      id="{uid}-key"
      class="input"
      type="password"
      autocomplete="off"
      spellcheck="false"
      placeholder={key.saved ? 'Replace...' : 'Paste key...'}
      bind:value={key.input}
    />
    <label for="{uid}-project">Project ID</label>
    <input
      id="{uid}-project"
      class="input"
      type="text"
      autocomplete="off"
      spellcheck="false"
      placeholder="Your Google Cloud project"
      bind:value={project.input}
    />
    <label for="{uid}-region">Region</label>
    <input
      id="{uid}-region"
      class="input"
      type="text"
      autocomplete="off"
      spellcheck="false"
      placeholder="Suggested region"
      bind:value={region.input}
    />
    <div class="col-start-2 flex items-center gap-2">
      <button type="button" class="btn {googleNames.length > 0 ? 'preset-filled-primary-500' : 'preset-tonal'}" onclick={saveGoogle} disabled={model.busy || googleNames.length === 0}>Save</button>
      <p class="ml-2 text-success-950-50" role="status">{googleSaved ? 'Saved.' : ''}</p>
    </div>
    {#if googleFailure}
      <p class="col-start-2 text-error-950-50" role="alert">
        Not saved: {GOOGLE_LABELS[googleFailure.name]}. {googleFailure.message}
      </p>
    {/if}
  </div>
</section>
