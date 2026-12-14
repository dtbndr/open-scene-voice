<script lang="ts">
  import { SegmentedControl } from '@skeletonlabs/skeleton-svelte';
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
    version = '',
    open = false,
    summaryLabel = ''
  }: {
    toolName: string;
    platform?: ToolPlatform | null;
    version?: string;
    open?: boolean;
    summaryLabel?: string;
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
  <details class="mt-3 border-t border-surface-200-800 pt-3" {open}>
    <summary class="cursor-pointer text-sm font-medium select-none {FOCUS_RING} rounded">
      {summaryLabel || TOOLS_WORDS.setupGuide}
    </summary>

    <div class="mt-3 space-y-3 text-sm">
      <p class="opacity-85">{resolveVersion(recipe.summary, version)}</p>

      {#if recipe.variants && recipe.variants.length > 0}
        <div class="space-y-1.5">
          <SegmentedControl
            value={resolved.variant?.id ?? ''}
            onValueChange={(details) => {
              if (details.value) {
                chosenVariant = details.value;
                copiedKey = null;
              }
            }}
          >
            <SegmentedControl.Label class="text-xs font-medium uppercase tracking-wide opacity-70">{TOOLS_WORDS.modelLabel}</SegmentedControl.Label>
            <SegmentedControl.Control class="flex-wrap">
              <SegmentedControl.Indicator />
              {#each recipe.variants as item (item.id)}
                <SegmentedControl.Item value={item.id} class="btn-sm">
                  <SegmentedControl.ItemText>{item.label}</SegmentedControl.ItemText>
                  <SegmentedControl.ItemHiddenInput />
                </SegmentedControl.Item>
              {/each}
            </SegmentedControl.Control>
          </SegmentedControl>
          {#if resolved.variant?.summary}
            <p class="opacity-80">{resolveVersion(resolved.variant.summary, version)}</p>
          {/if}
        </div>
      {/if}

      <div class="space-y-1.5">
        <SegmentedControl
          value={activeOs}
          onValueChange={(details) => {
            if (details.value) {
              chosenOs = details.value as OsKey;
              copiedKey = null;
            }
          }}
        >
          <SegmentedControl.Label class="text-xs font-medium uppercase tracking-wide opacity-70">{TOOLS_WORDS.osLabel}</SegmentedControl.Label>
          <SegmentedControl.Control class="flex-wrap">
            <SegmentedControl.Indicator />
            {#each OS_OPTIONS as opt (opt.key)}
              <SegmentedControl.Item value={opt.key} class="btn-sm">
                <SegmentedControl.ItemText>{opt.label}</SegmentedControl.ItemText>
                <SegmentedControl.ItemHiddenInput />
              </SegmentedControl.Item>
            {/each}
          </SegmentedControl.Control>
        </SegmentedControl>
      </div>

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
        {#if resolved.osRecipe.webSaveHint}
          <li>
            <p>{resolveVersion(resolved.osRecipe.webSaveHint, version)}</p>
          </li>
        {/if}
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
