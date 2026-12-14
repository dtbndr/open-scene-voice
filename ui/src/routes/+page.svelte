<script lang="ts">
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import LoadingState from '$lib/components/LoadingState.svelte';
  import PageHeader from '$lib/components/PageHeader.svelte';
  import VoiceSetupCard from '$lib/components/VoiceSetupCard.svelte';
  import { onMount, tick } from 'svelte';
  import { goto } from '$app/navigation';
  import { api, isProjectId } from '$lib/api/client';
  import { ApiError, NetworkError } from '$lib/api/errors';
  import type { KeysView, ProjectEntry, ToolsView } from '$lib/api/types';
  import { anySavedKey, localVoiceStatus, showVoiceSetupCard } from '$lib/onboarding';
  import { PANEL } from '$lib/shell/surfaces';

  let workspace = $state('');
  let projects = $state<ProjectEntry[]>([]);
  let keys = $state<KeysView | null>(null);
  let tools = $state<ToolsView | null>(null);
  let loaded = $state(false);
  let loadError = $state<string | null>(null);
  let name = $state('');
  let createError = $state<string | null>(null);
  let creating = $state(false);
  let nameInput = $state<HTMLInputElement>();

  const setupVisible = $derived(showVoiceSetupCard(keys, tools));

  function messageOf(error: unknown): string {
    return error instanceof ApiError || error instanceof NetworkError
      ? error.message
      : 'SceneVoice could not finish. Try again.';
  }

  function dateOf(seconds: number): string {
    return new Date(seconds * 1000).toLocaleDateString(undefined, {
      year: 'numeric',
      month: 'short',
      day: 'numeric'
    });
  }

  onMount(() => {
    let alive = true;
    let pollTimer: ReturnType<typeof setTimeout> | undefined;

    function stopPoll() {
      if (pollTimer !== undefined) {
        clearTimeout(pollTimer);
        pollTimer = undefined;
      }
    }

    function needsPoll(): boolean {
      return alive && !anySavedKey(keys) && localVoiceStatus(tools) === 'checking';
    }

    function schedulePoll() {
      stopPoll();
      if (!needsPoll()) return;
      pollTimer = setTimeout(() => {
        pollTimer = undefined;
        void pollToolsOnce();
      }, 750);
    }

    async function pollToolsOnce() {
      if (!alive) return;
      try {
        const nextTools = await api.tools();
        if (!alive) return;
        tools = nextTools;
      } catch {
        // Keep polling while checking if a transient error occurred.
      }
      if (needsPoll()) schedulePoll();
    }

    void (async () => {
      const [projectsRes, keysRes, toolsRes] = await Promise.allSettled([
        api.projects(),
        api.keys(),
        api.tools()
      ]);
      if (!alive) return;
      if (projectsRes.status === 'rejected') {
        loadError = messageOf(projectsRes.reason);
        return;
      }
      workspace = projectsRes.value.workspace;
      projects = projectsRes.value.projects;
      keys = keysRes.status === 'fulfilled' ? keysRes.value : null;
      tools = toolsRes.status === 'fulfilled' ? toolsRes.value : null;
      loaded = true;
      if (needsPoll()) schedulePoll();
      await tick();
      if (alive) nameInput?.focus();
    })();

    return () => {
      alive = false;
      stopPoll();
    };
  });

  async function create(event: SubmitEvent) {
    event.preventDefault();
    if (creating) return;
    creating = true;
    createError = null;
    try {
      const created = await api.createProject(name);
      if (!isProjectId(created.id)) {
        createError = 'SceneVoice could not finish. Try again.';
        return;
      }
      await goto(`/projects/${created.id}`);
    } catch (error) {
      createError = messageOf(error);
    } finally {
      creating = false;
    }
  }
</script>

<svelte:head>
  <title>Projects — SceneVoice</title>
</svelte:head>

<div class="max-w-3xl">
  <PageHeader title="Projects" subtitle={loaded ? `Your projects live in ${workspace}` : undefined} />

  {#if loadError}
    <p class="text-error-950-50" role="alert">{loadError}</p>
  {:else if !loaded}
    <LoadingState />
  {:else}
    <div class="space-y-4">
      {#if setupVisible}
        <VoiceSetupCard />
      {/if}

      <form class={PANEL} onsubmit={create}>
        {#if projects.length === 0}
          <p class="text-lg">Make your first project</p>
        {/if}
        <div class="flex flex-wrap items-center gap-3">
          <label for="new-project">New project</label>
          <input id="new-project" class="input max-w-xs" type="text" autocomplete="off" spellcheck="false" bind:this={nameInput} bind:value={name} />
          <button type="submit" class="btn preset-filled-primary-500" disabled={creating}>
            {#if creating}
              <LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Creating...
            {:else}
              Create
            {/if}
          </button>
        </div>
        {#if createError}
          <p class="text-error-950-50" role="alert">{createError}</p>
        {/if}
      </form>

      {#if projects.length > 0}
        <div class={PANEL}>
          <table class="table">
            <tbody>
              {#each projects as project (project.id)}
                <tr>
                  <td>
                    {#if isProjectId(project.id)}
                      <a class="font-semibold text-primary-950-50 underline" href={`/projects/${project.id}`}>{project.id}</a>
                    {:else}
                      <span>{project.id}</span>
                    {/if}
                  </td>
                  <td class="text-right text-sm opacity-70">{dateOf(project.modified)}</td>
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {/if}
    </div>
  {/if}
</div>
