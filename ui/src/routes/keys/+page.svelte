<script lang="ts">
  import PageHeader from '$lib/components/PageHeader.svelte';
  import { onMount } from 'svelte';
  import { goto } from '$app/navigation';
  import GoogleKeys from '$lib/components/GoogleKeys.svelte';
  import KeyRow from '$lib/components/KeyRow.svelte';
  import { firstLaunch } from '$lib/first-launch.svelte';
  import { KeysModel } from '$lib/keys.svelte';
  import { PANEL } from '$lib/shell/surfaces';

  const model = new KeysModel();

  onMount(() => {
    model.load();
  });
</script>

<PageHeader title="Keys" subtitle="Your keys stay on this computer. SceneVoice never shows a saved key back.">
  {#snippet actions()}
    {#if firstLaunch.value}
      <button type="button" class="btn preset-tonal" onclick={() => goto('/')}>Skip for now</button>
    {/if}
  {/snippet}
</PageHeader>

{#if model.loadError}
  <p class="text-error-950-50" role="alert">{model.loadError}</p>
{:else if !model.loaded}
  <p>Loading...</p>
{:else}
  <div class="max-w-3xl space-y-4">
    {#each model.ignored as name (name)}
      <p class="card preset-tonal-warning p-4">Your terminal sets {name}, which SceneVoice ignores here. Only keys saved on this page are used.</p>
    {/each}

    <GoogleKeys {model} />
    <KeyRow {model} name="ELEVENLABS_API_KEY" label="ElevenLabs voices" />
    <KeyRow {model} name="OPENROUTER_API_KEY" label="OpenRouter (line timing)" />

    <section class={PANEL}>
      <h2 class="h6">Which do I need?</h2>
      <ul class="list-disc space-y-1 pl-6">
        <li>Gemini voices need the Google Cloud key, project ID and region.</li>
        <li>ElevenLabs voices need the ElevenLabs key.</li>
        <li>Line timing for Gemini voices needs the OpenRouter key, unless you choose On this computer.</li>
      </ul>
    </section>
  </div>
{/if}
