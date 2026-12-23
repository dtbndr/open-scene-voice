<script lang="ts">
  import LoadingState from '$lib/components/LoadingState.svelte';
  import PageHeader from '$lib/components/PageHeader.svelte';
  // Screens 5 and 6: the choice view, the confirmation, progress, Cancel, the job-end rule and the failure and foreign-job
  // views. The logic lives in `VoiceController`; this page follows its address and renders.
  import { onMount, untrack } from 'svelte';
  import { page } from '$app/state';
  import { jobs } from '$lib/app.svelte';
  import { useDetailStore } from '$lib/project-detail.svelte';
  import MissingKeyPopup from '$lib/components/MissingKeyPopup.svelte';
  import VoiceCancelledView from '$lib/components/VoiceCancelledView.svelte';
  import VoiceChoice from '$lib/components/VoiceChoice.svelte';
  import VoiceDoneCard from '$lib/components/VoiceDoneCard.svelte';
  import VoiceConfirmDialog from '$lib/components/VoiceConfirmDialog.svelte';
  import VoiceFailureView from '$lib/components/VoiceFailureView.svelte';
  import VoiceProgress from '$lib/components/VoiceProgress.svelte';
  import { stepStates } from '$lib/steps/step-states';
  import { offeredModes } from '$lib/voice/cancelled';
  import { VoiceController } from '$lib/voice/controller.svelte';
  import { voiceFailureView } from '$lib/voice/failure';
  import { PROGRESS_WORDS, VOICE_WORDS, progressRows } from '$lib/voice/flow';
  const id = $derived(page.params.id ?? '');
  const ctl = new VoiceController(() => id);
  const voice = ctl.voice;
  const failure = $derived(voice.phase.phase === 'failed' ? voiceFailureView(voice.phase.failure, ctl.failedProvider) : null);
  // Review is available exactly when Voice is done (the strip's rule), so the offer reads it from there.
  const reviewOffered = $derived(ctl.detail !== null && stepStates(ctl.detail).review.available);
  const reviewHref = $derived(`/projects/${encodeURIComponent(id)}/review`);
  const voicedCount = $derived((ctl.detail?.audio?.scenes ?? []).filter((scene) => scene.voiced).length);
  // The page follows its address: another project's voice page starts from the choice view, whatever phase it was in.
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
  onMount(() => ctl.mount());
</script>
<svelte:head>
  <title>{id ? `${id} · ` : ''}Voice — SceneVoice</title>
</svelte:head>

{#if ctl.problem}
  <p class="text-error-950-50" role="alert">{ctl.problem}</p>
{:else if !ctl.detail || !ctl.catalog}
  <LoadingState />
{:else}
  {#if voice.notice}
    <p class="text-error-950-50" role="alert">{voice.notice}</p>
  {/if}
  {#if ctl.foreignBusy}
    <p role="status">{VOICE_WORDS.busyForeign}</p>
  {:else if ctl.fullView}
    <PageHeader title={VOICE_WORDS.title} />
    <VoiceDoneCard
      settings={ctl.detail.audio?.settings ?? null}
      catalog={ctl.catalog}
      voiced={voicedCount}
      reviewHref={reviewOffered ? reviewHref : null}
      onrestart={ctl.detail.can?.synth?.restart
        ? () => {
            voice.again = true;
            voice.mode = 'restart';
          }
        : undefined}
    />
  {:else if ctl.phase === 'starting'}
    <LoadingState label={PROGRESS_WORDS.starting} immediate />
  {:else if ctl.phase === 'running'}
    <VoiceProgress
      projectId={id}
      done={ctl.counts?.done ?? 0}
      total={ctl.counts?.total ?? ctl.pending.length}
      rows={progressRows(ctl.pending, ctl.ownView ? jobs.view.scenes : {})}
      canCancel={ctl.held.run !== null}
      cancelling={ctl.cancelling}
      oncancel={() => ctl.cancel()}
      local={ctl.runLocal}
    />
  {:else if ctl.phase === 'showing'}
    <PageHeader title={VOICE_WORDS.title} />
    <VoiceDoneCard settings={ctl.detail.audio?.settings ?? null} catalog={ctl.catalog} voiced={voicedCount} reviewHref={reviewOffered ? reviewHref : null} />
  {:else if ctl.phase === 'cancelled'}
    <PageHeader title={VOICE_WORDS.title} />
    <VoiceCancelledView
      voiced={ctl.sets.voiced}
      unvoiced={ctl.sets.unvoiced}
      offers={offeredModes(ctl.detail.can)}
      local={ctl.runLocal}
      onoffer={(mode) => ctl.offer(mode)}
      onback={() => voice.send({ type: 'back' })}
    />
  {:else if failure}
    <PageHeader title={VOICE_WORDS.title} />
    <VoiceFailureView {failure} provider={ctl.failedProvider} ontryagain={() => ctl.tryAgain()} onback={() => voice.send({ type: 'back' })} />
  {:else if ctl.phase === 'choose' || ctl.phase === 'popup' || ctl.phase === 'confirming'}
    <VoiceChoice
      catalog={ctl.catalog}
      model={voice}
      locked={ctl.locked}
      modes={ctl.modes}
      cost={ctl.cost}
      canPress={ctl.canPress}
      preparing={ctl.preparing}
      busy={jobs.active}
      unavailable={ctl.kind === null}
      markupWarnings={ctl.markupWarnings}
      onpress={() => ctl.press()}
      audition={ctl.audition}
    />
  {/if}
  {#if ctl.phase === 'popup'}
    <MissingKeyPopup missing={ctl.popupMissing} onsaved={() => ctl.afterPopup()} oncancel={() => voice.send({ type: 'popupCancel' })} />
  {/if}
  <VoiceConfirmDialog open={ctl.phase === 'confirming'} snapshot={ctl.snapshot} catalog={ctl.catalog} local={ctl.local} markupWarnings={ctl.snapshot?.markupWarnings ?? null} onconfirm={() => ctl.confirm()} ondismiss={() => ctl.dismissConfirmation()} />
{/if}
