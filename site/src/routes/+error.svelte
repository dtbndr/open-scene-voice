<script lang="ts">
  import { page } from '$app/state';
</script>

<svelte:head>
  <title>{page.status} — Voice Your Scenes</title>
</svelte:head>

<main class="mx-auto flex min-h-screen max-w-2xl flex-col items-start justify-center px-6 py-16">
  <p class="text-sm font-semibold uppercase tracking-wider text-primary-400">{page.status}</p>
  <h1 class="h1 mt-2">{page.error?.message ?? 'Page not found'}</h1>
  <a class="btn preset-filled-primary-500 mt-8" href="/">Back to home</a>
</main>
