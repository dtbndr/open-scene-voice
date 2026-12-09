<script lang="ts">
  import type { ToolPlatform } from '$lib/api/types';
  import { FOCUS_RING } from '$lib/shell/surfaces';
  import {
    OS_OPTIONS,
    type OsKey,
    osKeyFromPlatform,
    osRecipeFor,
    recipeForTool,
    resolveVersion
  } from '$lib/tool-setup';
  import { TOOLS_WORDS } from '$lib/tools.svelte';

  let {
    toolName,
    platform = null,
    version = ''
  }: {
    toolName: string;
    platform?: ToolPlatform | null;
    version?: string;
  } = $props();

  const recipe = $derived(recipeForTool(toolName));
  let chosenOs = $state<OsKey | null>(null);
  let chosenVariant = $state<string | null>(null);
  let copiedKey = $state<string | null>(null);

  const activeOs = $derived<OsKey>(chosenOs ?? osKeyFromPlatform(platform));
  const activeVariantId = $derived<string | undefined>(
    chosenVariant ?? recipe?.variants?.[0]?.id
  );
  const resolved = $derived(recipe ? osRecipeFor(recipe, activeOs, activeVariantId) : null);

  async function copyCommand(key: string, text: string): Promise<void> {
    try {
      await navigator.clipboard.writeText(text);
      copiedKey = key;
    } catch {
      copiedKey = null;
    }
  }
</script>

{#if recipe && resolved}
  <details class="mt-3 border-t border-surface-200-800 pt-3">
    <summary class="cursor-pointer text-sm font-medium select-none {FOCUS_RING} rounded">
      {TOOLS_WORDS.setupGuide}
    </summary>

    <div class="mt-3 space-y-3 text-sm">
      <p class="opacity-85">{resolveVersion(recipe.summary, version)}</p>

      <div class="space-y-1.5">
        <p class="text-xs font-medium uppercase tracking-wide opacity-70">{TOOLS_WORDS.osLabel}</p>
        <div class="flex flex-wrap gap-1.5" role="group" aria-label={TOOLS_WORDS.osLabel}>
          {#each OS_OPTIONS as opt (opt.key)}
            <button
              type="button"
              class="btn btn-sm {activeOs === opt.key ? 'preset-filled-primary-500' : 'preset-tonal'} {FOCUS_RING}"
              aria-pressed={activeOs === opt.key}
              onclick={() => {
                chosenOs = opt.key;
                copiedKey = null;
              }}
            >
              {opt.label}
            </button>
          {/each}
        </div>
      </div>

      {#if recipe.variants && recipe.variants.length > 0}
        <div class="space-y-1.5">
          <p class="text-xs font-medium uppercase tracking-wide opacity-70">{TOOLS_WORDS.modelLabel}</p>
          <div class="flex flex-wrap gap-1.5" role="group" aria-label={TOOLS_WORDS.modelLabel}>
            {#each recipe.variants as item (item.id)}
              <button
                type="button"
                class="btn btn-sm {resolved.variant?.id === item.id ? 'preset-filled-primary-500' : 'preset-tonal'} {FOCUS_RING}"
                aria-pressed={resolved.variant?.id === item.id}
                onclick={() => {
                  chosenVariant = item.id;
                  copiedKey = null;
                }}
              >
                {item.label}
              </button>
            {/each}
          </div>
          {#if resolved.variant?.summary}
            <p class="opacity-80">{resolveVersion(resolved.variant.summary, version)}</p>
          {/if}
        </div>
      {/if}

      <ol class="list-decimal space-y-3 pl-5">
        {#each resolved.osRecipe.steps as step, index (index)}
          {@const command = step.command ? resolveVersion(step.command, version) : null}
          {@const key = `${toolName}-${activeOs}-${activeVariantId ?? 'base'}-${index}`}
          <li class="space-y-1.5">
            <p>{resolveVersion(step.text, version)}</p>
            {#if command}
              <div class="flex items-start gap-2">
                <pre class="bg-surface-100-900 min-w-0 flex-1 overflow-x-auto rounded p-2 text-xs"><code class="select-all">{command}</code></pre>
                <button
                  type="button"
                  class="btn btn-sm preset-tonal shrink-0 {FOCUS_RING}"
                  onclick={() => copyCommand(key, command)}
                >
                  {copiedKey === key ? TOOLS_WORDS.copied : TOOLS_WORDS.copy}
                </button>
              </div>
            {/if}
          </li>
        {/each}
        <li>
          <p>{resolveVersion(resolved.osRecipe.webSaveHint, version)}</p>
        </li>
      </ol>

      {#if recipe.note}
        <p class="text-xs opacity-75">{resolveVersion(recipe.note, version)}</p>
      {/if}

      {#if recipe.footerNote}
        <p class="text-xs opacity-75">{resolveVersion(recipe.footerNote, version)}</p>
      {/if}
    </div>
  </details>
{/if}
