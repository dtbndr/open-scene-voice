<script lang="ts">
  import { CANONICAL_URL, GITHUB_INSTALL_GUIDE_URL, GITHUB_REPO_URL } from '$lib/links';
</script>

<svelte:head>
  <title>SceneVoice — Voice Your Scenes</title>
  <meta
    name="description"
    content="Turn a scene-marked creator script into a DaVinci Resolve timeline with linked voiceover and scene markers."
  />
  <link rel="canonical" href={CANONICAL_URL} />
  <meta property="og:title" content="SceneVoice — Voice Your Scenes" />
  <meta property="og:url" content={CANONICAL_URL} />
</svelte:head>

<main class="mx-auto max-w-4xl px-6 py-16">
  <h1 class="h1">SceneVoice</h1>
  <p class="mt-4 text-surface-200">
    Open-source local tool and done-for-you voiceover pipeline for DaVinci Resolve.
  </p>
  <div class="mt-6 flex flex-wrap gap-4">
    <a class="btn preset-filled-primary-500" href={GITHUB_INSTALL_GUIDE_URL}>Install guide</a>
    <a class="btn preset-outlined-surface-500" href={GITHUB_REPO_URL}>GitHub</a>
  </div>
</main>
