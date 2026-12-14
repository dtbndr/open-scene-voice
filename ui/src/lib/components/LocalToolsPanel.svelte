<script lang="ts">
  import CircleCheck from '@lucide/svelte/icons/circle-check';
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import type { ToolEntry, ToolSetting } from '$lib/api/types';
  import LoadingState from '$lib/components/LoadingState.svelte';
  import ToolSetupGuide from '$lib/components/ToolSetupGuide.svelte';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';
  import {
    TOOLS_WORDS,
    type ToolsModel,
    pathLabelFor,
    shouldOpenAdvanced,
    shouldOpenCustomModel,
    starterReadySummary
  } from '$lib/tools.svelte';

  let { model }: { model: ToolsModel } = $props();

  const starter = $derived(model.starterTool);
  const starterSummary = $derived(starter ? starterReadySummary(starter) : null);
  const starterSettings = $derived(starter ? model.settingsFor(starter.name) : []);
  const customOpen = $derived(shouldOpenCustomModel(starter, model.settings));
  const advancedOpen = $derived(shouldOpenAdvanced(model.settings));
  const firstDirtySetting = $derived(
    model.settings.find((setting) => {
      const draft = (model.inputs[setting.name] ?? '').trim();
      return draft !== '' && draft !== (setting.value ?? '').trim();
    })?.name ?? null
  );
</script>

{#snippet statusBadge(tool: ToolEntry)}
  {#if tool.state === 'checking'}
    <span class="badge preset-tonal" role="status">{TOOLS_WORDS.checking}</span>
  {:else if tool.state === 'ready'}
    <span class="badge preset-tonal-success inline-flex items-center gap-1" role="status">
      <CircleCheck size={14} aria-hidden="true" />{TOOLS_WORDS.ready}
    </span>
  {:else}
    <span class="badge preset-tonal-warning" role="status">{TOOLS_WORDS.notReady}</span>
  {/if}
{/snippet}

{#snippet settingField(setting: ToolSetting)}
  <div class="space-y-2">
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
        class="btn {firstDirtySetting === setting.name ? 'preset-filled-primary-500' : 'preset-tonal'} {FOCUS_RING}"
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
{/snippet}

{#if model.loadError}
  <p class="text-error-950-50" role="alert">{model.loadError}</p>
{:else if !model.loaded}
  <LoadingState />
{:else}
  <div class="max-w-3xl space-y-4">
    {#if starter}
      <section class={PANEL} data-testid="local-starter-card">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <h2 class="h6 m-0">{TOOLS_WORDS.labels[starter.name] ?? starter.name}</h2>
            {@render statusBadge(starter)}
          </div>
          <button
            type="button"
            class="btn btn-sm preset-tonal {FOCUS_RING}"
            onclick={() => model.check(starter.name)}
            disabled={starter.state === 'checking' || model.busy}
          >
            {#if starter.state === 'checking'}<LoaderCircle size={14} class="animate-spin shrink-0" aria-hidden="true" />{/if}{TOOLS_WORDS.checkAgain}
          </button>
        </div>

        {#if starter.path}
          <p class="mt-2 text-sm opacity-80">
            {pathLabelFor(starter.name)} <code class="select-all">{starter.path}</code>
          </p>
        {/if}

        {#if starterSummary}
          <p class="mt-2 text-sm" data-testid="starter-ready-summary">{starterSummary}</p>
        {/if}

        {#if starter.state === 'not_ready' && starter.message}
          <p class="mt-2 text-sm" role="status">{starter.message}</p>
        {/if}

        {#if model.error?.name === starter.name}
          <p class="text-error-950-50 mt-2 text-sm" role="alert">{model.error.message}</p>
        {/if}

        <ToolSetupGuide
          toolName={starter.name}
          platform={model.platform}
          version={model.version}
          open={starter.state !== 'ready'}
          summaryLabel={starter.state === 'ready' ? TOOLS_WORDS.addPackSummary : TOOLS_WORDS.setupGuide}
        />

        {#if starterSettings.length > 0}
          <details
            class="mt-3 border-t border-surface-200-800 pt-3"
            open={customOpen}
            data-testid="custom-model-drawer"
          >
            <summary class="cursor-pointer text-sm font-medium select-none {FOCUS_RING} rounded">
              {TOOLS_WORDS.customModelSummary}
            </summary>
            <div class="mt-3 space-y-3">
              {#if starter.custom_error}
                <p class="text-error-950-50 text-sm" role="alert">{starter.custom_error}</p>
              {/if}
              {#each starterSettings as setting (setting.name)}
                {@render settingField(setting)}
              {/each}
            </div>
          </details>
        {/if}
      </section>
    {/if}

    {#if model.advancedTools.length > 0}
      <details class={PANEL} open={advancedOpen} data-testid="advanced-local-http-drawer">
        <summary class="cursor-pointer text-sm font-medium select-none {FOCUS_RING} rounded">
          {TOOLS_WORDS.advancedSummary}
        </summary>

        <div class="mt-4 space-y-4">
          {#each model.advancedTools as tool (tool.name)}
            {@const settings = model.settingsFor(tool.name)}
            <section class="border-t border-surface-200-800 pt-4 first:border-t-0 first:pt-0">
              <div class="flex flex-wrap items-center justify-between gap-2">
                <div class="flex items-center gap-2">
                  <h3 class="h6 m-0">{TOOLS_WORDS.labels[tool.name] ?? tool.name}</h3>
                  {@render statusBadge(tool)}
                </div>
                <button
                  type="button"
                  class="btn btn-sm preset-tonal {FOCUS_RING}"
                  onclick={() => model.check(tool.name)}
                  disabled={tool.state === 'checking' || model.busy}
                >
                  {#if tool.state === 'checking'}<LoaderCircle size={14} class="animate-spin shrink-0" aria-hidden="true" />{/if}{TOOLS_WORDS.checkAgain}
                </button>
              </div>

              {#if tool.path}
                <p class="mt-2 text-sm opacity-80">
                  {pathLabelFor(tool.name)} <code class="select-all">{tool.path}</code>
                </p>
              {/if}

              {#if tool.state === 'not_ready' && tool.message}
                <p class="mt-2 text-sm" role="status">{tool.message}</p>
              {/if}

              {#if model.error?.name === tool.name}
                <p class="text-error-950-50 mt-2 text-sm" role="alert">{model.error.message}</p>
              {/if}

              {#each settings as setting (setting.name)}
                <div class="mt-3 border-t border-surface-200-800 pt-3">
                  {@render settingField(setting)}
                </div>
              {/each}

              <ToolSetupGuide toolName={tool.name} platform={model.platform} version={model.version} />
            </section>
          {/each}
        </div>
      </details>
    {/if}
  </div>
{/if}
