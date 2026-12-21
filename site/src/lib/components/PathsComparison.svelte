<script lang="ts">
  import Check from '@lucide/svelte/icons/check';
  import ExternalLink from '@lucide/svelte/icons/external-link';
  import { COMPARISON_PATHS } from '$lib/content';
</script>

<section id="paths" class="scroll-mt-24 space-y-8" aria-labelledby="paths-heading">
  <div class="max-w-2xl space-y-2">
    <p class="font-mono text-xs uppercase tracking-wider text-primary-400">Two ways to work</p>
    <h2 id="paths-heading" class="h2 text-surface-50">
      Run it yourself free, or hand us the script
    </h2>
    <p class="text-base text-surface-300">
      Same DaVinci Resolve output either way — linked per-scene WAVs, scene markers, line markers,
      and <code class="text-surface-100">scene_manifest.csv</code>.
    </p>
  </div>

  <div class="grid gap-6 lg:grid-cols-2">
    {#each COMPARISON_PATHS as path (path.id)}
      {@const isSelf = path.id === 'self'}
      <article
        class="flex flex-col justify-between gap-6 rounded-container border p-6 sm:p-7 {isSelf
          ? 'border-primary-500/70 bg-surface-900/90 shadow-lg shadow-primary-950/20'
          : 'border-surface-700 bg-surface-900/75'}"
      >
        <div class="space-y-5">
          <div class="space-y-2">
            <span
              class="badge font-mono text-xs uppercase tracking-wider {isSelf
                ? 'preset-filled-primary-500'
                : 'preset-tonal-surface'}"
            >
              {path.badge}
            </span>
            <h3 class="h3 text-surface-50">{path.title}</h3>
            <p class="text-sm text-surface-300">{path.subtitle}</p>
          </div>

          <p class="border-y border-surface-800 py-3 font-mono text-sm font-semibold text-surface-100">
            {path.priceLine}
          </p>

          <ul class="space-y-2.5 text-sm text-surface-200" role="list">
            {#each path.bullets as bullet (bullet)}
              <li class="flex items-start gap-2.5">
                <Check size={16} class="mt-0.5 shrink-0 text-primary-400" aria-hidden="true" />
                <span>{bullet}</span>
              </li>
            {/each}
          </ul>
        </div>

        <div class="flex flex-wrap gap-3 pt-2">
          <a
            href={path.primaryCta.href}
            target={path.primaryCta.external ? '_blank' : undefined}
            rel={path.primaryCta.external ? 'noopener noreferrer' : undefined}
            class="btn gap-2 {isSelf
              ? 'preset-filled-primary-500'
              : 'preset-filled-secondary-500'}"
          >
            <span>{path.primaryCta.label}</span>
            {#if path.primaryCta.external}
              <ExternalLink size={15} aria-hidden="true" />
            {/if}
          </a>

          {#if path.secondaryCta}
            <a
              href={path.secondaryCta.href}
              target={path.secondaryCta.external ? '_blank' : undefined}
              rel={path.secondaryCta.external ? 'noopener noreferrer' : undefined}
              class="btn preset-outlined-surface-500 gap-2"
            >
              <span>{path.secondaryCta.label}</span>
              {#if path.secondaryCta.external}
                <ExternalLink size={15} aria-hidden="true" />
              {/if}
            </a>
          {/if}
        </div>
      </article>
    {/each}
  </div>
</section>
