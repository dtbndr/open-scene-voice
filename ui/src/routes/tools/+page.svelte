<script lang="ts">
  import { onMount } from 'svelte';
  import CircleCheck from '@lucide/svelte/icons/circle-check';
  import PageHeader from '$lib/components/PageHeader.svelte';
  import ToolSetupGuide from '$lib/components/ToolSetupGuide.svelte';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';
  import { TOOLS_WORDS, ToolsModel, pathLabelFor } from '$lib/tools.svelte';

  const model = new ToolsModel();

  onMount(() => {
    void model.load();
    return () => model.stop();
  });
</script>

<PageHeader title={TOOLS_WORDS.title} subtitle={TOOLS_WORDS.subtitle} />

{#if model.loadError}
  <p class="text-error-950-50" role="alert">{model.loadError}</p>
{:else if !model.loaded}
  <p>Loading...</p>
{:else}
  <div class="max-w-3xl space-y-4">
    {#each model.tools as tool (tool.name)}
      {@const settings = model.settingsFor(tool.name)}
      <section class={PANEL}>
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <h2 class="h6 m-0">{TOOLS_WORDS.labels[tool.name] ?? tool.name}</h2>
            {#if tool.state === 'checking'}
              <span class="badge preset-tonal" role="status">{TOOLS_WORDS.checking}</span>
            {:else if tool.state === 'ready'}
              <span class="badge preset-tonal-success inline-flex items-center gap-1" role="status">
                <CircleCheck size={14} aria-hidden="true" />{TOOLS_WORDS.ready}
              </span>
            {:else}
              <span class="badge preset-tonal-warning" role="status">{TOOLS_WORDS.notReady}</span>
            {/if}
          </div>
          <button
            type="button"
            class="btn btn-sm preset-tonal {FOCUS_RING}"
            onclick={() => model.check(tool.name)}
            disabled={tool.state === 'checking' || model.busy}
          >
            {TOOLS_WORDS.checkAgain}
          </button>
        </div>

        {#if tool.path}
          <p class="mt-2 text-sm opacity-80">{pathLabelFor(tool.name)} <code class="select-all">{tool.path}</code></p>
        {/if}

        {#if tool.state === 'not_ready' && tool.message}
          <p class="mt-2 text-sm" role="status">{tool.message}</p>
        {/if}

        {#if model.error?.name === tool.name}
          <p class="text-error-950-50 mt-2 text-sm" role="alert">{model.error.message}</p>
        {/if}

        {#each settings as setting (setting.name)}
          <div class="mt-3 space-y-2 border-t border-surface-200-800 pt-3">
            <label for={`tool-${setting.name}`} class="block text-sm font-medium">
              {TOOLS_WORDS.settingLabels[setting.name] ?? setting.name}
            </label>
            <div class="flex flex-wrap items-center gap-2">
              <input
                id={`tool-${setting.name}`}
                class="input min-w-0 flex-1"
                type="text"
                autocomplete="off"
                spellcheck="false"
                bind:value={model.inputs[setting.name]}
                disabled={model.busy}
              />
              <button
                type="button"
                class="btn preset-filled-primary-500 {FOCUS_RING}"
                onclick={() => model.save(setting.name)}
                disabled={model.busy || (model.inputs[setting.name] ?? '').trim() === ''}
              >
                {TOOLS_WORDS.save}
              </button>
              {#if setting.source === 'tools file'}
                <button
                  type="button"
                  class="btn preset-tonal {FOCUS_RING}"
                  onclick={() => model.remove(setting.name)}
                  disabled={model.busy}
                >
                  {TOOLS_WORDS.remove}
                </button>
              {/if}
            </div>
            {#if setting.source === 'environment'}
              <p class="text-sm opacity-75">{TOOLS_WORDS.fromEnv}</p>
            {:else if setting.source === 'tools file'}
              <p class="text-sm opacity-75">{TOOLS_WORDS.fromFile}</p>
            {/if}
            {#if setting.problem}
              <p class="text-error-950-50 text-sm" role="alert">{setting.problem}</p>
            {/if}
            {#if model.error?.name === setting.name}
              <p class="text-error-950-50 text-sm" role="alert">{model.error.message}</p>
            {/if}
          </div>
        {/each}

        <ToolSetupGuide toolName={tool.name} platform={model.platform} version={model.version} />
      </section>
    {/each}
  </div>
{/if}
