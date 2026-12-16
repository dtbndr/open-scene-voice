<script lang="ts">
  // Top-level /voices route (WS79 slice C): upload, record, design, and manage reusable voices.
  import { onMount } from 'svelte';
  import PageHeader from '$lib/components/PageHeader.svelte';
  import VoicesPanel from '$lib/components/VoicesPanel.svelte';
  import { SHELL_WORDS, SUBTITLES } from '$lib/shell/words';
  import { VoicesController } from '$lib/voices/controller.svelte';

  const ctl = new VoicesController();

  onMount(() => ctl.mount());
</script>

<svelte:head>
  <title>Voices — SceneVoice</title>
</svelte:head>

<PageHeader title={SHELL_WORDS.voices} subtitle={SUBTITLES.voices} />
<VoicesPanel {ctl} />
