<script lang="ts">
  import { onMount } from 'svelte';
  import LoadingState from '$lib/components/LoadingState.svelte';

  type Part = { text: string; code?: boolean; bold?: boolean; italic?: boolean };
  type ListItem = { parts: Part[]; children?: Part[][] };
  type Block = { kind: string; level?: number; text?: string; parts?: Part[]; items?: ListItem[] };

  let blocks = $state.raw<Block[] | null>(null);
  let failed = $state(false);

  onMount(async () => {
    try {
      const response = await fetch('/guide.json', { credentials: 'same-origin' });
      if (!response.ok) throw new Error('missing');
      const data: unknown = await response.json();
      const list = (data as { blocks?: unknown }).blocks;
      if (!Array.isArray(list)) throw new Error('shape');
      blocks = list as Block[];
    } catch {
      failed = true;
    }
  });

  function level(value: number | undefined): number {
    return typeof value === 'number' ? Math.min(Math.max(Math.trunc(value) || 2, 1), 6) : 2;
  }
  // Literal class names so Tailwind emits them; smaller than Skeleton's page-title sizes.
  const SIZES = ['h3', 'h4', 'h5', 'h6', 'h6', 'h6'];
</script>

<svelte:head>
  <title>Script guide - SceneVoice</title>
</svelte:head>

<article class="max-w-2xl space-y-3 leading-relaxed">
  <p class="opacity-70">Back to the script: close this tab. Your script is still open in the first tab.</p>
  {#if failed}
    <p role="alert">The script guide could not be loaded. Close this tab and try again.</p>
  {:else if blocks === null}
    <LoadingState />
  {:else}
    {#each blocks as block, index (index)}
      {#if block.kind === 'heading'}
        <svelte:element this={`h${level(block.level)}`} class="mt-4 {SIZES[level(block.level) - 1]}"
          >{#if block.parts}{@render runs(block.parts)}{:else}{block.text ?? ''}{/if}</svelte:element
        >
      {:else if block.kind === 'paragraph'}
        <p>{@render runs(block.parts ?? [])}</p>
      {:else if block.kind === 'list'}
        <ul class="list-disc space-y-1 pl-6">
          {#each block.items ?? [] as item, itemIndex (itemIndex)}
            <li>
              {@render runs(item.parts)}
              {#if item.children?.length}
                <ul class="mt-1 list-disc space-y-1 pl-6">
                  {#each item.children as child, childIndex (childIndex)}
                    <li>{@render runs(child)}</li>
                  {/each}
                </ul>
              {/if}
            </li>
          {/each}
        </ul>
      {:else if block.kind === 'code'}
        <pre class="pre"><code class="code">{block.text ?? ''}</code></pre>
      {:else}
        <p>{block.text ?? ''}</p>
      {/if}
    {/each}
  {/if}
</article>

{#snippet runs(parts: Part[])}{#each parts as part, partIndex (partIndex)}{#if part.code}<code class="code">{part.text}</code>{:else if part.bold}<strong>{part.text}</strong>{:else if part.italic}<em>{part.text}</em>{:else}{part.text}{/if}{/each}{/snippet}
