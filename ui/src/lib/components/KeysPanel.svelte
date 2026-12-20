<script lang="ts">
  import LoadingState from '$lib/components/LoadingState.svelte';
  import PageHeader from '$lib/components/PageHeader.svelte';
  import KeyRow from '$lib/components/KeyRow.svelte';
  import type { KeyName } from '$lib/api/types';
  import { ELEVENLABS_KEY_SCOPE_NOTE, KEY_LABELS } from '$lib/keys.svelte';
  import type { KeysModel } from '$lib/keys.svelte';
  import { PANEL } from '$lib/shell/surfaces';

  const ROW_ORDER: readonly KeyName[] = ['OPENROUTER_API_KEY', 'DEEPGRAM_API_KEY', 'ELEVENLABS_API_KEY'];

  let {
    model,
    showContinue,
    anyDraft,
    onsaved
  }: {
    model: KeysModel;
    showContinue: boolean;
    anyDraft: boolean;
    onsaved?: () => void;
  } = $props();

  const firstDraftName = $derived(ROW_ORDER.find((name) => model.fields[name].input.trim() !== '') ?? null);
</script>

<div class="max-w-3xl">
  <PageHeader title="Keys" subtitle="Your keys stay on this computer. SceneVoice never shows a saved key back.">
    {#snippet actions()}
      {#if showContinue}
        <a href="/" class="btn {anyDraft ? 'preset-tonal' : 'preset-filled-primary-500'}">Continue to Projects</a>
      {/if}
    {/snippet}
  </PageHeader>

  {#if model.loadError}
    <p class="text-error-950-50" role="alert">{model.loadError}</p>
  {:else if !model.loaded}
    <LoadingState />
  {:else}
    <div class="space-y-4">
      {#each model.ignored as name (name)}
        <p class="card preset-tonal-warning p-4">Your terminal sets {name}, which SceneVoice ignores here. Only keys saved on this page are used.</p>
      {/each}

      <section class={PANEL} aria-label="Local voices">
        <h2 class="h6">No API key? Use free offline voices</h2>
        <p class="text-sm opacity-80">
          Local voices run on this computer with no account or API key. Set them up in Local tools or audition one first.
        </p>
        <div class="flex flex-wrap items-center gap-2">
          <a href="/tools" class="btn preset-tonal">Local tools</a>
          <a href="/try" class="btn preset-tonal">Try a voice</a>
        </div>
      </section>

      {#each ROW_ORDER as name (name)}
        <KeyRow
          {model}
          {name}
          label={KEY_LABELS[name]}
          note={name === 'ELEVENLABS_API_KEY' ? ELEVENLABS_KEY_SCOPE_NOTE : ''}
          {onsaved}
          primary={firstDraftName === name}
        />
      {/each}

      <section class={PANEL}>
        <h2 class="h6">Which do I need?</h2>
        <ul class="list-disc space-y-1 pl-6">
          <li>Free offline voices (<code>scenevoice-local</code>) and local HTTP servers need no API key — set them up in <a class="underline" href="/tools">Local tools</a>.</li>
          <li>OpenRouter voices, line timing (unless you choose On this computer), and Beats need the OpenRouter key.</li>
          <li>Deepgram voices need the Deepgram key.</li>
          <li>ElevenLabs voices need the ElevenLabs key.</li>
        </ul>
      </section>
    </div>
  {/if}
</div>
