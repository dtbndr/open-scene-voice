<script lang="ts">
  import { Accordion } from '@skeletonlabs/skeleton-svelte';
  import ChevronDown from '@lucide/svelte/icons/chevron-down';
  import { FAQ_ENTRIES } from '$lib/content';
</script>

<section id="faq" class="scroll-mt-24 space-y-8" aria-labelledby="faq-heading">
  <div class="max-w-2xl space-y-2">
    <p class="font-mono text-xs uppercase tracking-wider text-primary-900 dark:text-primary-400">FAQ</p>
    <h2 id="faq-heading" class="h2 text-surface-950-50">Common questions</h2>
  </div>

  <Accordion
    collapsible
    defaultValue={[FAQ_ENTRIES[0]?.id ?? 'editors']}
    class="divide-y divide-surface-200-800 rounded-container border border-surface-200-800 bg-white/50 dark:border-surface-700 dark:bg-surface-900/80"
  >
    {#each FAQ_ENTRIES as item (item.id)}
      <Accordion.Item value={item.id}>
        <Accordion.ItemTrigger
          class="group flex w-full items-center justify-between gap-4 px-5 py-4 text-left text-base font-semibold text-surface-950-50 transition hover:bg-surface-200/40 dark:hover:bg-surface-800/50"
        >
          <span>{item.question}</span>
          <Accordion.ItemIndicator
            class="shrink-0 text-surface-600 transition-transform duration-200 data-[state=open]:rotate-180 dark:text-surface-400"
          >
            <ChevronDown size={18} aria-hidden="true" />
          </Accordion.ItemIndicator>
        </Accordion.ItemTrigger>
        <Accordion.ItemContent class="px-5 pb-5 text-sm leading-relaxed text-surface-800 dark:text-surface-300">
          {item.answer}
        </Accordion.ItemContent>
      </Accordion.Item>
    {/each}
  </Accordion>
</section>
