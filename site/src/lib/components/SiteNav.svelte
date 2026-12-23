<script lang="ts">
  import { AppBar } from '@skeletonlabs/skeleton-svelte';
  import { NAV_LINKS } from '$lib/content';
  import { GITHUB_REPO_URL } from '$lib/links';

  let { showSectionLinks = true }: { showSectionLinks?: boolean } = $props();
</script>

<AppBar
  class="sticky top-0 z-40 border-b border-surface-200-800 bg-surface-50/90 backdrop-blur-md dark:bg-surface-950/90"
>
  <AppBar.Toolbar class="mx-auto flex w-full max-w-6xl items-center justify-between gap-4 px-4 py-3 sm:px-6">
    <AppBar.Lead class="flex items-center gap-6">
      <a
        href="/"
        class="inline-flex items-center gap-2.5 text-surface-950-50 transition hover:text-primary-800 dark:hover:text-primary-400"
        aria-label="VoiceYourScenes home"
      >
        <svg
          width="24"
          height="24"
          viewBox="0 0 24 24"
          fill="none"
          aria-hidden="true"
          class="shrink-0 text-primary-700 dark:text-primary-500"
        >
          <rect x="2" y="9" width="3" height="6" rx="1.5" fill="currentColor" />
          <rect x="7" y="5" width="3" height="14" rx="1.5" fill="currentColor" />
          <rect x="12" y="3" width="3" height="18" rx="1.5" fill="currentColor" />
          <rect x="17" y="7" width="3" height="10" rx="1.5" fill="currentColor" />
        </svg>
        <span class="text-base font-semibold tracking-tight">VoiceYourScenes</span>
      </a>

      {#if showSectionLinks}
        <nav aria-label="Primary sections" class="hidden items-center gap-5 md:flex">
          {#each NAV_LINKS as item (item.href)}
            <a
              href={item.href}
              class="text-sm text-surface-800 transition hover:text-surface-950 dark:text-surface-300 dark:hover:text-surface-50"
            >
              {item.label}
            </a>
          {/each}
        </nav>
      {/if}
    </AppBar.Lead>

    <AppBar.Trail class="flex items-center gap-2.5">
      <a
        href={GITHUB_REPO_URL}
        target="_blank"
        rel="noopener noreferrer"
        class="btn btn-sm preset-outlined-surface-500 hidden sm:inline-flex"
      >
        GitHub
      </a>
      <a
        href={showSectionLinks ? '#install' : '/#install'}
        class="btn btn-sm preset-filled-primary-500"
      >
        Install free
      </a>
    </AppBar.Trail>
  </AppBar.Toolbar>
</AppBar>
