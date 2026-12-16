<script lang="ts">
  import '../app.css';
  import { onMount } from 'svelte';
  import { page } from '$app/state';
  import { AppBar } from '@skeletonlabs/skeleton-svelte';
  import ChevronRight from '@lucide/svelte/icons/chevron-right';
  import ExternalLink from '@lucide/svelte/icons/external-link';
  import { isProjectId } from '$lib/api/client';
  import { connection } from '$lib/app.svelte';
  import EarlierRunPage from '$lib/components/EarlierRunPage.svelte';
  import StoppedPage from '$lib/components/StoppedPage.svelte';
  import { SHELL_WORDS } from '$lib/shell/words';

  let { children } = $props();

  onMount(() => {
    connection.start();
    return () => connection.stop();
  });

  // Inside a project the breadcrumb names it (the folder name is the project's only name).
  const projectId = $derived(isProjectId(page.params.id ?? '') ? (page.params.id ?? '') : null);
  const onProjects = $derived(page.url.pathname === '/');
  const onVoices = $derived(page.url.pathname === '/voices');
  const onTry = $derived(page.url.pathname === '/try');
  const onProject = $derived(projectId !== null && page.url.pathname === `/projects/${encodeURIComponent(projectId)}`);
  const onKeys = $derived(page.url.pathname === '/keys');
  const onTools = $derived(page.url.pathname === '/tools');
  const onGuide = $derived(page.url.pathname === '/guide');
  // One centred column on every page, the bar's contents aligned to it. One width for all pages (the Script editor
  // included) so the bar and the strip never jump between steps.
  const column = 'max-w-5xl';
  const NAV_LINK = 'btn btn-sm hover:preset-tonal';
</script>

{#if connection.state === 'stopped'}
  <StoppedPage />
{:else if connection.state === 'earlier'}
  <EarlierRunPage />
{:else}
  <AppBar class="border-b border-surface-200-800 px-0 py-2">
    <AppBar.Toolbar class={['mx-auto w-full px-6 grid-cols-[1fr_auto]', column]}>
      <AppBar.Lead class="flex min-w-0 items-center gap-2" aria-label={SHELL_WORDS.breadcrumb}>
        <a href="/" class="font-semibold">SceneVoice</a>
        {#if projectId}
          <ChevronRight size={16} class="opacity-60" aria-hidden="true" />
          <a href={`/projects/${encodeURIComponent(projectId)}`} class="truncate" aria-current={onProject ? 'page' : undefined}>{projectId}</a>
        {/if}
      </AppBar.Lead>
      <AppBar.Trail class="items-center" aria-label={SHELL_WORDS.mainNav}>
        <a href="/" class={[NAV_LINK, onProjects && 'preset-tonal font-semibold']} aria-current={onProjects ? 'page' : undefined}>{SHELL_WORDS.projects}</a>
        <a href="/voices" class={[NAV_LINK, onVoices && 'preset-tonal font-semibold']} aria-current={onVoices ? 'page' : undefined}>{SHELL_WORDS.voices}</a>
        <a href="/try" class={[NAV_LINK, onTry && 'preset-tonal font-semibold']} aria-current={onTry ? 'page' : undefined}>{SHELL_WORDS.try}</a>
        <a href="/keys" class={[NAV_LINK, onKeys && 'preset-tonal font-semibold']} aria-current={onKeys ? 'page' : undefined}>{SHELL_WORDS.keys}</a>
        <a href="/tools" class={[NAV_LINK, onTools && 'preset-tonal font-semibold']} aria-current={onTools ? 'page' : undefined}>{SHELL_WORDS.tools}</a>
        <a href="/guide" class={[NAV_LINK, onGuide && 'preset-tonal font-semibold']} aria-current={onGuide ? 'page' : undefined} target="_blank" rel="noopener">{SHELL_WORDS.guide}<ExternalLink size={14} class="opacity-70" aria-hidden="true" /></a>
      </AppBar.Trail>
    </AppBar.Toolbar>
  </AppBar>
  <main class="bg-surface-50-950 min-h-[calc(100vh-3.5rem)]">
    <div class={['mx-auto w-full px-6 pt-6 pb-12', column]}>
      {@render children()}
    </div>
  </main>
{/if}
