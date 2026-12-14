<script lang="ts">
  import { onMount } from 'svelte';
  import { api } from '$lib/api/client';
  import { KEY_NAMES } from '$lib/api/types';
  import KeysPanel from '$lib/components/KeysPanel.svelte';
  import { KeysModel } from '$lib/keys.svelte';
  import { showContinueToProjects } from '$lib/onboarding';

  const model = new KeysModel();
  let savedThisVisit = $state(false);
  let zeroProjects = $state(false);

  const anySaved = $derived(KEY_NAMES.some((name) => model.fields[name].saved));
  const anyDraft = $derived(KEY_NAMES.some((name) => model.fields[name].input.trim() !== ''));
  const showContinue = $derived(showContinueToProjects(savedThisVisit, anySaved, zeroProjects));

  onMount(() => {
    let alive = true;
    void model.load();
    void (async () => {
      try {
        const list = await api.projects();
        if (alive) zeroProjects = list.projects.length === 0;
      } catch {
        // Leave zeroProjects false if projects lookup fails.
      }
    })();
    return () => {
      alive = false;
    };
  });
</script>

<svelte:head>
  <title>Keys — SceneVoice</title>
</svelte:head>

<KeysPanel {model} {showContinue} {anyDraft} onsaved={() => (savedThisVisit = true)} />
