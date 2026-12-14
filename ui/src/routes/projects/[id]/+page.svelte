<script lang="ts">
  import { beforeNavigate } from '$app/navigation';
  import { page } from '$app/state';
  import { api } from '$lib/api/client';
  import { ApiError, FIXED_MESSAGE, NetworkError } from '$lib/api/errors';
  import { jobs } from '$lib/app.svelte';
  import LoadingState from '$lib/components/LoadingState.svelte';
  import NextStep from '$lib/components/NextStep.svelte';
  import ScriptEditor from '$lib/components/ScriptEditor.svelte';
  import { useDetailStore } from '$lib/project-detail.svelte';
  import { ScriptModel } from '$lib/script/script.svelte';
  import { stepStates } from '$lib/steps/step-states';

  const LEAVE_QUESTION = 'You have changes that are not saved. Leave without saving?';

  const id = $derived(page.params.id ?? '');
  const store = useDetailStore();
  const detail = $derived(store.detail);
  const states = $derived(detail ? stepStates(detail) : null);
  let script = $state.raw<ScriptModel | null>(null);
  let problem = $state<string | null>(null);

  function words(error: unknown): string {
    return error instanceof ApiError || error instanceof NetworkError ? error.message : FIXED_MESSAGE;
  }

  async function refresh(forId: string): Promise<void> {
    const fresh = await api.project(forId);
    store.put(forId, fresh);
  }

  // The project follows the address: a new id starts a new model and a new load.
  $effect(() => {
    const current = id;
    const model = new ScriptModel(current, { jobActive: () => jobs.active, reread: () => refresh(current) });
    let alive = true;
    script = model;
    problem = null;
    (async () => {
      try {
        const first = await api.project(current);
        if (!alive) return;
        store.put(current, first);
        await model.load();
      } catch (error) {
        if (alive) problem = words(error);
      }
    })();
    return () => {
      alive = false;
      model.dispose();
    };
  });

  beforeNavigate((navigation) => {
    if (!script?.dirty) return;
    if (navigation.type === 'leave') navigation.cancel(); // closing the tab: the browser asks
    else if (!window.confirm(LEAVE_QUESTION)) navigation.cancel();
  });
</script>

<svelte:head>
  <title>{id ? `${id} · ` : ''}Script — SceneVoice</title>
</svelte:head>

{#if problem}
  <p class="text-error-950-50" role="alert">{problem}</p>
{:else if script?.loadError}
  <p class="text-error-950-50" role="alert">{script.loadError}</p>
{:else if !script || !script.loaded || !detail}
  <LoadingState />
{:else}
  <ScriptEditor model={script} />
  {#if !script.dirty && states?.voice.available}
    <NextStep href={`/projects/${encodeURIComponent(id)}/voice`} label="Next: Voice" />
  {/if}
{/if}
