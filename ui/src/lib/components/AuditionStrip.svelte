<script lang="ts">
  // Reusable quick voice audition strip (WS73). Owns its own MissingKeyPopup, AuditionConfirmDialog,
  // and VoiceFailureView (with KeysDialog) so /try and /projects/[id]/voice share identical modal wiring.
  import { onMount, untrack } from 'svelte';
  import { Collapsible } from '@skeletonlabs/skeleton-svelte';
  import ChevronDown from '@lucide/svelte/icons/chevron-down';
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import Pause from '@lucide/svelte/icons/pause';
  import Play from '@lucide/svelte/icons/play';
  import Square from '@lucide/svelte/icons/square';
  import type { Catalog } from '$lib/api/types';
  import type { AuditionController } from '$lib/audition/controller.svelte';
  import { AUDITION_MAX_CHARS, AUDITION_WORDS } from '$lib/audition/sample';
  import AuditionConfirmDialog from '$lib/components/AuditionConfirmDialog.svelte';
  import MissingKeyPopup from '$lib/components/MissingKeyPopup.svelte';
  import VoiceFailureView from '$lib/components/VoiceFailureView.svelte';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';

  let {
    ctl,
    catalog,
    title = AUDITION_WORDS.title,
    primary = true,
    collapsible = false
  }: {
    ctl: AuditionController;
    catalog: Catalog | null;
    title?: string;
    primary?: boolean;
    collapsible?: boolean;
  } = $props();

  onMount(() => ctl.mount());

  $effect(() => {
    void ctl.currentSignature;
    untrack(() => ctl.syncSignature());
  });
</script>

{#snippet stripBody()}
  <div>
    <label class="sr-only" for="audition-sample-text">{AUDITION_WORDS.sampleLabel}</label>
    <textarea
      id="audition-sample-text"
      class="textarea w-full"
      rows="3"
      placeholder={AUDITION_WORDS.samplePlaceholder}
      value={ctl.text}
      oninput={(e) => ctl.setText(e.currentTarget.value)}
    ></textarea>
    {#if ctl.overLimit}
      <p class="mt-1 text-sm text-error-950-50" role="alert">{AUDITION_WORDS.overLimit}</p>
    {/if}
  </div>

  <div class="flex flex-wrap items-center gap-2">
    <button
      type="button"
      class="btn {primary ? 'preset-filled-primary-500' : 'preset-tonal'} {FOCUS_RING}"
      onclick={() => ctl.play()}
      disabled={!ctl.canPlay}
    >
      {#if ctl.phase === 'synthesizing'}
        <LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />{AUDITION_WORDS.synthesizing}
      {:else if ctl.checkingKeys}
        <LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Checking...
      {:else if ctl.isPlaying}
        <Pause size={16} aria-hidden="true" />{AUDITION_WORDS.pauseSample}
      {:else}
        <Play size={16} aria-hidden="true" />{AUDITION_WORDS.playSample}
      {/if}
    </button>

    {#if ctl.isLoaded}
      <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => ctl.stop()}>
        <Square size={16} aria-hidden="true" />{AUDITION_WORDS.stopSample}
      </button>
      {#if ctl.lastDurationS !== null}
        <span class="text-sm tabular-nums opacity-70">{ctl.lastDurationS.toFixed(1)}s</span>
      {/if}
    {/if}

    <span class="ml-auto text-sm tabular-nums {ctl.overLimit ? 'text-error-950-50 font-medium' : 'opacity-70'}">
      {ctl.charCount.toLocaleString('en-GB')} / {AUDITION_MAX_CHARS.toLocaleString('en-GB')}
    </span>
  </div>

  {#if ctl.notice}
    <p class="preset-tonal-error rounded-base px-3 py-2 text-sm" role="alert">{ctl.notice}</p>
  {/if}

  {#if ctl.phase === 'failed' && ctl.failureView}
    <VoiceFailureView
      failure={ctl.failureView}
      provider={ctl.failedProvider}
      ontryagain={() => ctl.tryAgain()}
      onback={() => ctl.dismissFailure()}
    />
  {/if}
{/snippet}

{#if collapsible}
  <section class={PANEL} aria-label={title}>
    <Collapsible defaultOpen={false} class="items-stretch gap-3">
      <Collapsible.Trigger class="flex w-full items-center justify-between gap-2 rounded text-left {FOCUS_RING}">
        <span class="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <span class="h6 m-0">{title}</span>
          <span class="text-sm font-normal opacity-70">Optional · play a short sample before generating</span>
        </span>
        <Collapsible.Indicator class="group shrink-0 opacity-70">
          <ChevronDown size={16} class="transition-transform group-data-[state=open]:rotate-180" aria-hidden="true" />
        </Collapsible.Indicator>
      </Collapsible.Trigger>
      <Collapsible.Content class="w-full space-y-3">
        {@render stripBody()}
      </Collapsible.Content>
    </Collapsible>
  </section>
{:else}
  <section class="{PANEL} space-y-3" aria-label={title}>
    <h2 class="h6 m-0">{title}</h2>
    {@render stripBody()}
  </section>
{/if}

{#if ctl.phase === 'popup'}
  <MissingKeyPopup
    missing={ctl.popupMissing}
    onsaved={() => ctl.afterPopup()}
    oncancel={() => ctl.dismissPopup()}
  />
{/if}

<AuditionConfirmDialog
  open={ctl.phase === 'confirming'}
  characters={ctl.confirmSnapshot?.characters ?? 0}
  model={ctl.confirmSnapshot?.model ?? ''}
  unsupportedTags={ctl.confirmSnapshot?.unsupportedTags ?? []}
  pauseRequests={ctl.confirmSnapshot?.pauseRequests ?? 1}
  {catalog}
  onconfirm={() => ctl.confirm()}
  ondismiss={() => ctl.dismissConfirm()}
/>
