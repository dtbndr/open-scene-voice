<script lang="ts">
  // Screen 7: play each scene back and redo one. The logic lives in `ReviewController`; this page follows its address and renders.
  import { onMount, untrack } from 'svelte';
  import { page } from '$app/state';
  import { jobs } from '$lib/app.svelte';
  import { useDetailStore } from '$lib/project-detail.svelte';
  import LoadingState from '$lib/components/LoadingState.svelte';
  import MissingKeyPopup from '$lib/components/MissingKeyPopup.svelte';
  import PageHeader from '$lib/components/PageHeader.svelte';
  import NextStep from '$lib/components/NextStep.svelte';
  import ReviewAlignCard from '$lib/components/ReviewAlignCard.svelte';
  import ReviewAlignDialog from '$lib/components/ReviewAlignDialog.svelte';
  import ReviewConfirmDialog from '$lib/components/ReviewConfirmDialog.svelte';
  import ReviewScene from '$lib/components/ReviewScene.svelte';
  import VoiceFailureView from '$lib/components/VoiceFailureView.svelte';
  import VoiceProgress from '$lib/components/VoiceProgress.svelte';
  import { player } from '$lib/player.svelte';
  import { PROGRESS_WORDS, progressRows } from '$lib/voice/flow';
  import { SUBTITLES } from '$lib/shell/words';
  import { stepStates } from '$lib/steps/step-states';
  import { voiceFailureView } from '$lib/voice/failure';
  import { REVIEW_WORDS, sceneState } from '$lib/voice/review';
  import { ReviewController } from '$lib/voice/review.svelte';
  const id = $derived(page.params.id ?? '');
  const ctl = new ReviewController(() => id);
  const failure = $derived(ctl.failure ? voiceFailureView(ctl.failure, ctl.failedProvider) : null);
  // The page follows its address: another project's review page starts from scene 1, whatever it was doing.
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
  // The scene list: every script scene with its state (unvoiced, changed, marked or not).
  const sceneRows = $derived(
    ctl.ordinals.map((ordinal) => ({
      ordinal,
      state: sceneState(ctl.detail?.audio?.scenes.find((candidate) => candidate.ordinal === ordinal), store.approved(ordinal))
    }))
  );
  // One orange action per screen: Try again while a redo has failed, else Sounds good while this scene is voiced and unmarked, else Next: Pack.
  const markPending = $derived(ctl.entry?.voiced === true && !store.approved(ctl.scene));
  onMount(() => ctl.mount());
</script>
<svelte:head>
  <title>{id ? `${id} · ` : ''}Review — SceneVoice</title>
</svelte:head>

{#if ctl.problem}
  <p class="text-error-950-50" role="alert">{ctl.problem}</p>
{:else if !ctl.detail}
  <LoadingState />
{:else}
  <!-- One h1: while a redo is running, VoiceProgress renders the page's header. -->
  {#if ctl.redoing === null || ctl.held.run === null}
    <PageHeader title={REVIEW_WORDS.title} subtitle={SUBTITLES.review} />
  {/if}
  {#if ctl.notice}
    <p class="text-error-950-50" role="alert">{ctl.notice}</p>
  {/if}
  {#if ctl.redoing !== null}
    {#if ctl.held.run === null}
      <LoadingState label={PROGRESS_WORDS.starting} immediate />
    {:else}
      <VoiceProgress
        projectId={id}
        done={ctl.counts?.done ?? 0}
        total={ctl.counts?.total ?? 1}
        rows={progressRows([ctl.redoing], ctl.ownView ? jobs.view.scenes : {})}
        canCancel={true}
        cancelling={ctl.cancelling}
        oncancel={() => ctl.cancel()}
        local={ctl.redoWords.free}
      />
    {/if}
  {:else}
    {#if failure}
      <VoiceFailureView {failure} provider={ctl.failedProvider} ontryagain={() => ctl.askRedo()} onback={() => (ctl.failure = null)} />
    {/if}
    <div class="flex flex-col gap-6">
    <ReviewAlignCard align={ctl.align} detail={ctl.detail} />
    <ReviewScene
      ordinal={ctl.scene}
      entry={ctl.entry}
      settings={ctl.detail.audio?.settings}
      nonce={ctl.audioNonce}
      scenes={sceneRows}
      hasPrevious={ctl.previous !== null}
      hasNext={ctl.next !== null}
      redo={ctl.redo}
      approved={store.approved(ctl.scene)}
      primary={!failure}
      playing={player.playing && player.ordinal === ctl.scene}
      position={player.ordinal === ctl.scene ? player.timeMs : 0}
      duration={player.ordinal === ctl.scene && player.durationMs > 0 ? player.durationMs : (ctl.entry?.duration_ms ?? 0)}
      loaded={player.ordinal === ctl.scene}
      lines={ctl.timings.lines}
      lit={ctl.timings.lit}
      ontoggle={() => ctl.toggle(ctl.scene)}
      onseek={(ms) => player.seek(ms)}
      onselect={(ordinal) => ctl.select(ordinal)}
      onprevious={() => ctl.goto(ctl.previous)}
      onnext={() => ctl.nextScene()}
      onredo={() => ctl.askRedo()}
      onapprove={() => ctl.approve(store, id)}
    />
    </div>
    {#if stepStates(ctl.detail).pack.available}
      <NextStep href={`/projects/${encodeURIComponent(id)}/pack`} label={REVIEW_WORDS.nextPack} primary={!markPending && !failure} />
    {/if}
  {/if}
  {#if ctl.align.phase === 'popup'}
    <MissingKeyPopup missing={ctl.align.popupMissing} onsaved={() => ctl.align.afterPopup()} oncancel={() => ctl.align.dismiss()} />
  {/if}
  <ReviewAlignDialog open={ctl.align.phase === 'confirming'} align={ctl.align} />
  <ReviewConfirmDialog
    open={ctl.snapshot !== null}
    snapshot={ctl.snapshot}
    settings={ctl.detail.audio?.settings}
    catalog={ctl.catalog}
    markupWarnings={ctl.snapshot?.markupWarnings ?? null}
    onconfirm={() => ctl.confirm()}
    ondismiss={() => ctl.dismissConfirmation()}
  />
{/if}
