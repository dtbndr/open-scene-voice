<script lang="ts">
  import { onMount } from 'svelte';
  import LocalToolsPanel from '$lib/components/LocalToolsPanel.svelte';
  import PageHeader from '$lib/components/PageHeader.svelte';
  import { TOOLS_WORDS, ToolsModel } from '$lib/tools.svelte';

  const model = new ToolsModel();

  onMount(() => {
    void model.load();
    return () => model.stop();
  });
</script>

<svelte:head>
  <title>Local tools — SceneVoice</title>
</svelte:head>

<div class="max-w-3xl">
  <PageHeader title={TOOLS_WORDS.title} subtitle={TOOLS_WORDS.subtitle} />
  <LocalToolsPanel {model} />
</div>
