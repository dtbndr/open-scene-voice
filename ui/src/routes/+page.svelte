<script lang="ts">
  import PageHeader from '$lib/components/PageHeader.svelte';
  import { onMount, tick } from 'svelte';
  import { goto } from '$app/navigation';
  import { api, isProjectId } from '$lib/api/client';
  import { ApiError, NetworkError } from '$lib/api/errors';
  import type { ProjectEntry } from '$lib/api/types';
  import { firstLaunch, launchCheck } from '$lib/first-launch.svelte';
  import { PANEL } from '$lib/shell/surfaces';

  let workspace = $state('');
  let projects = $state<ProjectEntry[]>([]);
  let loaded = $state(false);
  let loadError = $state<string | null>(null);
  let name = $state('');
  let createError = $state<string | null>(null);
  let creating = $state(false);
  let nameInput = $state<HTMLInputElement>();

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

  onMount(async () => {
    try {
      const [keys, list] = await Promise.all([api.keys(), api.projects()]);
      workspace = list.workspace;
      projects = list.projects;
      loaded = true;
      let redirected = false;
      if (!launchCheck.done) {
        launchCheck.done = true;
        const anyKey = Object.values(keys.keys).some((status) => status.saved);
        if (!anyKey && list.projects.length === 0) {
          redirected = true;
          firstLaunch.value = true;
          await goto('/keys');
        }
      }
      // Focus the name field only once the list is shown and the first-launch check did not send the creator to Keys.
      if (!redirected) {
        await tick();
        nameInput?.focus();
      }
    } catch (error) {
      launchCheck.done = true;
      loadError = messageOf(error);
    }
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

<PageHeader title="Projects" subtitle={loaded ? `Your projects live in ${workspace}` : undefined} />

{#if loadError}
  <p class="text-error-950-50" role="alert">{loadError}</p>
{:else if !loaded}
  <p>Loading...</p>
{:else}
  <div class="max-w-3xl space-y-4">
    <form class={PANEL} onsubmit={create}>
      {#if projects.length === 0}
        <p class="text-lg">Make your first project</p>
      {/if}
      <div class="flex flex-wrap items-center gap-3">
        <label for="new-project">New project</label>
        <input id="new-project" class="input max-w-xs" type="text" autocomplete="off" spellcheck="false" bind:this={nameInput} bind:value={name} />
        <button type="submit" class="btn preset-filled-primary-500" disabled={creating}>Create</button>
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
