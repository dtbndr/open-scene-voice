<script lang="ts">
  // Top-level /try route (WS73): instant text-to-play voice auditioning without creating a project.
  import { onMount } from 'svelte';
  import PageHeader from '$lib/components/PageHeader.svelte';
  import TryPanel from '$lib/components/TryPanel.svelte';
  import { TryController } from '$lib/audition/try.svelte';
  import { SHELL_WORDS, SUBTITLES } from '$lib/shell/words';

  const ctl = new TryController();

  onMount(() => ctl.mount());
</script>

<svelte:head>
  <title>Try — SceneVoice</title>
</svelte:head>

<PageHeader title={SHELL_WORDS.try} subtitle={SUBTITLES.try} />
<TryPanel {ctl} />
