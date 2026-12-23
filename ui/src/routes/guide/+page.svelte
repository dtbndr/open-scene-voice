<script lang="ts">
  import { onMount } from 'svelte';
  import LoadingState from '$lib/components/LoadingState.svelte';
  import { PANEL } from '$lib/shell/surfaces';

  type Part = { text: string; code?: boolean; bold?: boolean; italic?: boolean };
  type ListItem = { parts: Part[]; children?: Part[][] };
  type Block = { kind: string; level?: number; text?: string; parts?: Part[]; items?: ListItem[]; id?: string };
  type Section = { id: string; heading: Block; body: Block[] };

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

  const grouped = $derived.by(() => {
    const intro: Block[] = [];
    const sections: Section[] = [];
    if (!blocks) return { intro, sections };
    let current: Section | null = null;
    blocks.forEach((block, index) => {
      if (block.kind === 'heading' && level(block.level) === 2) {
        current = { id: block.id || `section-${index}`, heading: block, body: [] };
        sections.push(current);
      } else if (current) {
        current.body.push(block);
      } else {
        intro.push(block);
      }
    });
    return { intro, sections };
  });
</script>

<svelte:head>
  <title>Script guide - SceneVoice</title>
</svelte:head>

<article class="max-w-3xl space-y-6">
  <p class="text-sm opacity-70">Back to the script: close this tab. Your script is still open in the first tab.</p>
  {#if failed}
    <p role="alert">The script guide could not be loaded. Close this tab and try again.</p>
  {:else if blocks === null}
    <LoadingState />
  {:else}
    {#if grouped.sections.length === 0 && grouped.intro.length > 0}
      <div class="{PANEL} space-y-4">
        {#each grouped.intro as block, index (index)}
          {@render contentBlock(block)}
        {/each}
      </div>
    {:else}
      {#if grouped.intro.length > 0}
        <header class="space-y-2">
          {#each grouped.intro as block, index (index)}
            {#if block.kind === 'heading' && level(block.level) === 1}
              <h1 class="h2">
                {#if block.parts}{@render runs(block.parts)}{:else}{block.text ?? ''}{/if}
              </h1>
            {:else if block.kind === 'paragraph'}
              <p class="text-base leading-relaxed opacity-90">{@render runs(block.parts ?? [])}</p>
            {:else}
              {@render contentBlock(block)}
            {/if}
          {/each}
        </header>
      {/if}

      {#if grouped.sections.length > 0}
        <nav aria-label="On this page" class="{PANEL} py-4">
          <p class="text-xs font-semibold uppercase tracking-wider opacity-70">On this page</p>
          <div class="flex flex-wrap gap-2">
            {#each grouped.sections as section (section.id)}
              <a href={`#${section.id}`} class="btn btn-sm preset-tonal">
                {#if section.heading.parts}{@render runs(section.heading.parts)}{:else}{section.heading.text ?? ''}{/if}
              </a>
            {/each}
          </div>
        </nav>

        {#each grouped.sections as section (section.id)}
          <section id={section.id} class="{PANEL} scroll-mt-6 space-y-4">
            <h2 class="h4 border-b border-surface-200-800 pb-2">
              {#if section.heading.parts}{@render runs(section.heading.parts)}{:else}{section.heading.text ?? ''}{/if}
            </h2>
            {#each section.body as block, index (index)}
              {@render contentBlock(block)}
            {/each}
          </section>
        {/each}
      {/if}
    {/if}
  {/if}
</article>

{#snippet contentBlock(block: Block)}
  {#if block.kind === 'heading'}
    {@const headingLevel = level(block.level)}
    <svelte:element this={`h${headingLevel}`} class={headingLevel === 3 ? 'h5 pt-2' : 'h6 pt-1'}>
      {#if block.parts}{@render runs(block.parts)}{:else}{block.text ?? ''}{/if}
    </svelte:element>
  {:else if block.kind === 'paragraph'}
    <p class="leading-relaxed">{@render runs(block.parts ?? [])}</p>
  {:else if block.kind === 'list'}
    <ul class="list-disc space-y-2 pl-6 leading-relaxed">
      {#each block.items ?? [] as item, itemIndex (itemIndex)}
        <li>
          {@render runs(item.parts)}
          {#if item.children?.length}
            <ul class="mt-2 list-disc space-y-1.5 pl-6 text-sm opacity-90">
              {#each item.children as child, childIndex (childIndex)}
                <li>{@render runs(child)}</li>
              {/each}
            </ul>
          {/if}
        </li>
      {/each}
    </ul>
  {:else if block.kind === 'code'}
    <pre class="overflow-x-auto rounded-base border border-surface-200-800 bg-white/75 p-3.5 font-mono text-sm leading-relaxed text-surface-950-50 dark:bg-surface-950/80"><code>{block.text ?? ''}</code></pre>
  {:else}
    <p class="leading-relaxed">{block.text ?? ''}</p>
  {/if}
{/snippet}

{#snippet runs(parts: Part[])}{#each parts as part, partIndex (partIndex)}{#if part.code}<code class="code text-[0.9em]">{part.text}</code>{:else if part.bold}<strong>{part.text}</strong>{:else if part.italic}<em>{part.text}</em>{:else}{part.text}{/if}{/each}{/snippet}
