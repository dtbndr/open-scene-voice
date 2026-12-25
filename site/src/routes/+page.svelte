<script lang="ts">
  import ArrowRight from '@lucide/svelte/icons/arrow-right';
  import Check from '@lucide/svelte/icons/check';
  import Download from '@lucide/svelte/icons/download';
  import ExternalLink from '@lucide/svelte/icons/external-link';
  import FaqSection from '$lib/components/FaqSection.svelte';
  import InstallSection from '$lib/components/InstallSection.svelte';
  import ResolveDemo from '$lib/components/ResolveDemo.svelte';
  import SiteFooter from '$lib/components/SiteFooter.svelte';
  import SiteNav from '$lib/components/SiteNav.svelte';
  import VoiceSamplePlayer from '$lib/components/VoiceSamplePlayer.svelte';
  import { CAPABILITIES, HERO, MARKUP_CALLOUT, SITE_NOTICES, WORKFLOW_STAGES } from '$lib/content';
  import { CANONICAL_URL } from '$lib/links';

  const pageTitle = 'SceneVoice — Local open-source AI voiceover studio';
  const pageDescription =
    'Open-source MIT local AI voiceover studio (Web Studio, CLI, agent skills & local MCP server) for scripted video — portable {{...}} pauses & delivery markup, offline voices, cloning & Voice Design, BYOK cloud models, 1-scene revisions, and editor-ready WAVs, markers, and DaVinci Resolve timelines.';
  const ogImageUrl = `${CANONICAL_URL}/img/scene-1.webp`;
</script>

<svelte:head>
  <title>{pageTitle}</title>
  <meta name="description" content={pageDescription} />
  <link rel="canonical" href={CANONICAL_URL} />
  <meta property="og:type" content="website" />
  <meta property="og:title" content={pageTitle} />
  <meta property="og:description" content={pageDescription} />
  <meta property="og:url" content={CANONICAL_URL} />
  <meta property="og:image" content={ogImageUrl} />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content={pageTitle} />
  <meta name="twitter:description" content={pageDescription} />
  <meta name="twitter:image" content={ogImageUrl} />
</svelte:head>

<div class="flex min-h-screen flex-col bg-surface-50-950 text-surface-950-50">
  <SiteNav />

  <main class="mx-auto w-full max-w-6xl flex-1 space-y-24 px-4 py-14 sm:px-6 sm:py-20">
    <!-- Hero -->
    <section class="space-y-8" aria-labelledby="hero-heading">
      <div class="max-w-3xl space-y-5">
        <p class="inline-flex items-center gap-2 rounded-full border border-primary-700/40 bg-primary-500/15 px-3.5 py-1 font-mono text-xs font-medium text-primary-950 dark:border-primary-500/40 dark:bg-primary-500/10 dark:text-primary-300">
          {HERO.eyebrow}
        </p>

        <h1
          id="hero-heading"
          class="text-4xl font-semibold tracking-tight text-surface-950-50 sm:text-5xl lg:text-6xl"
        >
          {HERO.headline}
        </h1>

        <p class="text-lg leading-relaxed text-surface-800 dark:text-surface-300 sm:text-xl">
          {HERO.subheadline}
        </p>

        <div class="flex flex-wrap items-center gap-4 pt-2">
          <a href={HERO.primaryCta.href} class="btn btn-lg preset-filled-primary-500 gap-2">
            <Download size={18} aria-hidden="true" />
            <span>{HERO.primaryCta.label}</span>
          </a>

          <a
            href={HERO.secondaryCta.href}
            target={HERO.secondaryCta.external ? '_blank' : undefined}
            rel={HERO.secondaryCta.external ? 'noopener noreferrer' : undefined}
            class="btn btn-lg preset-outlined-surface-500 gap-2"
          >
            <span>{HERO.secondaryCta.label}</span>
            {#if HERO.secondaryCta.external}
              <ExternalLink size={16} aria-hidden="true" />
            {/if}
          </a>
        </div>
      </div>

      <ul
        class="grid gap-3 border-t border-surface-200-800 pt-6 text-sm text-surface-800 dark:text-surface-300 sm:grid-cols-2 lg:grid-cols-4"
        role="list"
      >
        {#each HERO.highlights as item (item)}
          <li class="flex items-center gap-2">
            <Check size={16} class="shrink-0 text-primary-800 dark:text-primary-400" aria-hidden="true" />
            <span>{item}</span>
          </li>
        {/each}
      </ul>
    </section>

    <!-- Editor-ready export demo -->
    <section id="demo" class="scroll-mt-24 space-y-6" aria-labelledby="demo-heading">
      <div class="max-w-2xl space-y-2">
        <p class="font-mono text-xs uppercase tracking-wider text-primary-900 dark:text-primary-400">
          Editor-ready export
        </p>
        <h2 id="demo-heading" class="h2 text-surface-950-50">
          Per-scene WAVs, timed markers, and one-step timeline import.
        </h2>
        <p class="text-base text-surface-800 dark:text-surface-300">
          Export ordered per-scene WAVs and <code class="text-surface-950 dark:text-surface-100">scene_manifest.csv</code>
          for any editor — or import <code class="text-surface-950 dark:text-surface-100">resolve_timeline.otio</code> into
          DaVinci Resolve in one step with clips, pauses, and scene/line markers already placed.
        </p>
      </div>

      <ResolveDemo />
    </section>

    <!-- 5-voice, 5-scene audio sample player -->
    <section id="samples" class="scroll-mt-24 space-y-6" aria-labelledby="samples-heading">
      <div class="flex flex-col gap-2 sm:flex-row sm:items-end sm:justify-between">
        <div class="max-w-2xl space-y-2">
          <p class="font-mono text-xs uppercase tracking-wider text-primary-900 dark:text-primary-400">
            Voice samples
          </p>
          <h2 id="samples-heading" class="h2 text-surface-950-50">
            Audition 5 voices across 5 scenes
          </h2>
          <p class="text-base text-surface-800 dark:text-surface-300">
            Switch voices mid-script, click any scene to jump, or compare Scene 1 across all five
            voices in sequence.
          </p>
        </div>
        <p class="font-mono text-xs text-surface-700 dark:text-surface-400">{SITE_NOTICES.aiVoiceDisclosure}</p>
      </div>

      <VoiceSamplePlayer />
    </section>

    <!-- Workflow & capabilities -->
    <section id="workflow" class="scroll-mt-24 space-y-10" aria-labelledby="workflow-heading">
      <div class="max-w-2xl space-y-2">
        <p class="font-mono text-xs uppercase tracking-wider text-primary-900 dark:text-primary-400">
          Pipeline & capabilities
        </p>
        <h2 id="workflow-heading" class="h2 text-surface-950-50">
          Four deterministic stages: plan → synth → align → pack
        </h2>
        <p class="text-base text-surface-800 dark:text-surface-300">
          Every project runs the same local pipeline whether you click through Web Studio or script
          it in your terminal.
        </p>
      </div>

      <ol class="grid gap-4 sm:grid-cols-2 lg:grid-cols-4" role="list">
        {#each WORKFLOW_STAGES as stage, index (stage.id)}
          <li
            class="flex min-w-0 flex-col justify-between gap-3 rounded-container border border-surface-200-800 bg-white/50 p-5 dark:border-surface-700 dark:bg-surface-900/80"
          >
            <div class="min-w-0 space-y-2">
              <div class="flex min-w-0 items-start justify-between gap-2">
                <code
                  class="inline-block max-w-full whitespace-normal break-words rounded-base border border-surface-200 bg-surface-50/90 px-2 py-1 text-xs leading-snug text-primary-950 dark:border-transparent dark:bg-surface-950 dark:text-primary-300"
                >
                  {stage.command}
                </code>
                {#if index < WORKFLOW_STAGES.length - 1}
                  <ArrowRight
                    size={14}
                    class="mt-1 hidden shrink-0 text-surface-600 dark:text-surface-500 lg:block"
                    aria-hidden="true"
                  />
                {/if}
              </div>
              <h3 class="h5 text-surface-950-50">{stage.title}</h3>
              <p class="text-sm leading-relaxed text-surface-800 dark:text-surface-300">{stage.description}</p>
            </div>
          </li>
        {/each}
      </ol>

      <div class="grid gap-4 md:grid-cols-2">
        {#each CAPABILITIES as cap (cap.title)}
          <article class="min-w-0 rounded-container border border-surface-200-800 bg-white/40 p-5 dark:border-surface-800 dark:bg-surface-950/80">
            <h3 class="h5 text-surface-950-50">{cap.title}</h3>
            <p class="mt-2 text-sm leading-relaxed text-surface-800 dark:text-surface-300">{cap.description}</p>
          </article>
        {/each}
      </div>

      <aside
        class="grid min-w-0 gap-5 rounded-container border border-surface-200-800 bg-white/50 p-5 dark:border-surface-700 dark:bg-surface-900/80 md:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)] md:items-center sm:p-6"
        aria-label="Portable script markup"
      >
        <div class="min-w-0 space-y-3">
          <h3 class="h5 text-surface-950-50">{MARKUP_CALLOUT.title}</h3>
          <p class="text-sm leading-relaxed text-surface-800 dark:text-surface-300">
            {MARKUP_CALLOUT.summary}
          </p>
          <a
            href={MARKUP_CALLOUT.docsUrl}
            target="_blank"
            rel="noopener noreferrer"
            class="btn btn-sm preset-outlined-surface-500 inline-flex gap-1.5"
          >
            <span>{MARKUP_CALLOUT.docsLabel}</span>
            <ExternalLink size={14} aria-hidden="true" />
          </a>
        </div>

        <div class="min-w-0 rounded-base border border-surface-200 bg-white/85 p-3.5 dark:border-surface-800 dark:bg-surface-950">
          <pre class="overflow-x-auto text-xs leading-relaxed text-surface-950 dark:text-surface-100 sm:text-sm"><code>{MARKUP_CALLOUT.example}</code></pre>
        </div>
      </aside>
    </section>

    <!-- Verbatim 4-step v0.10.1 install -->
    <InstallSection />

    <!-- Skeleton Accordion FAQ -->
    <FaqSection />
  </main>

  <SiteFooter />
</div>
