<script lang="ts">
  // Screen 8: packing for Resolve. Pack never aligns (Review does); this page shows the markers status and posts `pack`. The logic lives in `PackController`; this page follows its address and renders.
  import { onMount, untrack } from 'svelte';
  import { page } from '$app/state';
  import { jobs } from '$lib/app.svelte';
  import { useDetailStore } from '$lib/project-detail.svelte';
  import LoadingState from '$lib/components/LoadingState.svelte';
  import PackFailureView from '$lib/components/PackFailureView.svelte';
  import PackFinished from '$lib/components/PackFinished.svelte';
  import PackMarkers from '$lib/components/PackMarkers.svelte';
  import PackProgress from '$lib/components/PackProgress.svelte';
  import { PackController } from '$lib/pack/controller.svelte';
  import { canDownload } from '$lib/pack/rules';
  import { PACK_WORDS, markersLine } from '$lib/pack/words';
  import PageHeader from '$lib/components/PageHeader.svelte';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';
  import { SUBTITLES } from '$lib/shell/words';
  const id = $derived(page.params.id ?? '');
  const ctl = new PackController(() => id);
  // The page follows its address: another project's pack page starts from idle, whatever it was doing.
  $effect(() => {
    const mine = id;
    untrack(() => ctl.follow(mine));
  });
  // Every new job JSON (poll or stream) is an observation of the held run.
  $effect(() => {
    const seen = jobs.view.current;
    untrack(() => ctl.see(seen));
  });
  // Each read the controller makes also fills the shared detail store (the strip reads it). The id is read untracked:
  // after an address change the controller clears its detail first, so nothing of the old project is written.
  const store = useDetailStore();
  $effect(() => {
    const read = ctl.detail;
    if (read) untrack(() => store.put(id, read));
  });
  // Packed: the done card comes first and its Show in Finder is the primary; the Pack button becomes a tonal "Pack again" (WS57 slice I).
  const packed = $derived(ctl.detail?.pack?.manifest ? true : false);
  onMount(() => ctl.mount());
</script>

{#snippet markersAndFinished(primary: boolean)}
  {#if ctl.detail}
    {#if packed && ctl.detail.pack}
      <PackFinished
        projectId={id}
        timeline={ctl.detail.pack.timeline === true}
        canDownload={canDownload(ctl.detail, jobs.active)}
        {primary}
        onreveal={() => ctl.reveal()}
      />
    {/if}
    <PackMarkers
      markersText={markersLine(ctl.detail.line_markers)}
      canPack={ctl.detail.can?.pack === true}
      primary={primary && !packed}
      again={packed}
      onpack={() => ctl.run()}
    />
  {/if}
{/snippet}

<svelte:head>
  <title>{id ? `${id} · ` : ''}Pack — SceneVoice</title>
</svelte:head>

{#if ctl.problem}
  <p class="text-error-950-50" role="alert">{ctl.problem}</p>
{:else if !ctl.detail}
  <LoadingState />
{:else}
  {#if ctl.phase === 'running'}
    <PackProgress title={PACK_WORDS.packing} />
  {:else if ctl.phase === 'failed' && ctl.failure}
    <PageHeader title={PACK_WORDS.title} subtitle={SUBTITLES.pack} />
    <PackFailureView
      failure={ctl.failure}
      ontryagain={() => ctl.retry()}
      onback={() => ctl.back()}
    />
  {:else if ctl.phase === 'stopped'}
    <!-- One primary: Try again. Pack (or Pack again) and Show in Finder are tonal here (WS57 slices G and I). -->
    <PageHeader title={PACK_WORDS.title} subtitle={SUBTITLES.pack} />
    {@render markersAndFinished(false)}
    <section class="{PANEL} mt-4">
      <p role="status">{ctl.notice}</p>
      <div class="flex flex-wrap gap-2 pt-1">
        <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" onclick={() => ctl.retry()}>{PACK_WORDS.tryAgain}</button>
        <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => ctl.back()}>{PACK_WORDS.back}</button>
      </div>
    </section>
  {:else if ctl.foreignBusy}
    <PageHeader title={PACK_WORDS.title} subtitle={SUBTITLES.pack} />
    <section class={PANEL}><p role="status">{PACK_WORDS.busy}</p></section>
  {:else if ctl.detail.can?.pack !== true}
    <PageHeader title={PACK_WORDS.title} subtitle={SUBTITLES.pack} />
    <section class={PANEL}><p>{PACK_WORDS.needsVoice}</p></section>
  {:else}
    <PageHeader title={PACK_WORDS.title} subtitle={SUBTITLES.pack} />
    {#if ctl.notice}
      <p class="text-error-950-50 mb-3" role="alert">{ctl.notice}</p>
    {/if}
    {@render markersAndFinished(true)}
  {/if}
{/if}
