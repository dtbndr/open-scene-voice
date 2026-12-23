<script lang="ts">
  import ArrowLeft from '@lucide/svelte/icons/arrow-left';
  import SiteFooter from '$lib/components/SiteFooter.svelte';
  import SiteNav from '$lib/components/SiteNav.svelte';
</script>

<svelte:head>
  <title>Page not found — Voice Your Scenes</title>
  <meta name="robots" content="noindex" />
</svelte:head>

<div class="flex min-h-screen flex-col bg-surface-50-950 text-surface-950-50">
  <SiteNav showSectionLinks={false} />

  <main class="mx-auto flex w-full max-w-2xl flex-1 flex-col items-start justify-center px-4 py-20 sm:px-6">
    <p class="font-mono text-xs font-semibold uppercase tracking-wider text-primary-900 dark:text-primary-400">
      Error 404
    </p>
    <h1 class="h1 mt-2 text-surface-950-50">Page not found</h1>
    <p class="mt-4 text-base leading-relaxed text-surface-800 dark:text-surface-300">
      That page does not exist on Voice Your Scenes. Head back to the home page to explore the
      Resolve demo, audition voices, or install SceneVoice.
    </p>
    <a class="btn preset-filled-primary-500 mt-8 gap-2" href="/">
      <ArrowLeft size={16} aria-hidden="true" />
      <span>Back to home</span>
    </a>
  </main>

  <SiteFooter />
</div>
