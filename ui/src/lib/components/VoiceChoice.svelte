<script lang="ts">
  import AuditionStrip from '$lib/components/AuditionStrip.svelte';
  import PageHeader from '$lib/components/PageHeader.svelte';
  import VoicePicker from '$lib/components/VoicePicker.svelte';
  import { SUBTITLES } from '$lib/shell/words';
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import Mic from '@lucide/svelte/icons/mic';
  // Screen 5: provider, voice, delivery style, the cost line and "Next: Generate". All strings are in
  // VOICE_WORDS (proposed wording). With `locked` (voice the rest) the settings are shown read-only from the record.
  import type { AudioSettings, Catalog } from '$lib/api/types';
  import type { AuditionController } from '$lib/audition/controller.svelte';
  import { VOICE_WORDS, costLine, isChecking, isLocal, localNotReady, localNotReadyText, modelLabel, providerOf, type VoiceMode } from '$lib/voice/flow';
  import { markupWarningLines, type MarkupWarnings } from '$lib/voice/markup';
  import type { VoiceModel } from '$lib/voice/voice.svelte';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';

  let {
    catalog,
    model,
    locked,
    modes,
    cost,
    canPress,
    preparing = false,
    busy,
    unavailable,
    markupWarnings = null,
    onpress,
    audition
  }: {
    catalog: Catalog;
    model: VoiceModel;
    locked: AudioSettings | null;
    modes: VoiceMode[];
    cost: { scenes: number; characters: number } | null;
    canPress: boolean;
    preparing?: boolean;
    busy: boolean;
    unavailable: boolean;
    markupWarnings?: MarkupWarnings | null;
    onpress: () => void;
    audition?: AuditionController;
  } = $props();

  const activeModel = $derived(locked?.model || model.resolvedModelId || model.modelId);
  const activeSpec = $derived(providerOf(catalog, activeModel));
  const lockedModel = $derived(locked?.model ? modelLabel(catalog, locked.model) : '');
  const warningLines = $derived(
    markupWarningLines(markupWarnings, { modelName: activeModel ? modelLabel(catalog, activeModel, true) : undefined })
  );
</script>

<PageHeader title={VOICE_WORDS.title} subtitle={locked ? undefined : SUBTITLES.voice} />

<div class="space-y-4">
  {#if modes.length > 1}
    <div class={PANEL}>
      <div class="flex flex-wrap gap-x-8 gap-y-2" role="radiogroup" aria-label="What to do">
        {#each modes as option (option)}
          <label class="flex items-center gap-2">
            <input class="radio" type="radio" name="voice-mode" value={option} checked={model.mode === option} onchange={() => (model.mode = option)} />
            {option === 'rest' ? VOICE_WORDS.modeRest : VOICE_WORDS.modeRestart}
          </label>
        {/each}
      </div>
    </div>
  {/if}

  {#if locked}
    <section class={PANEL}>
      <p>{VOICE_WORDS.restNote}</p>
      <dl class="grid max-w-xl grid-cols-[8rem_1fr] gap-x-2 gap-y-1">
        <dt class="opacity-80">{VOICE_WORDS.provider}</dt>
        <dd class="m-0">{lockedModel}</dd>
        <dt class="opacity-80">{VOICE_WORDS.voice}</dt>
        <dd class="m-0">{locked.voice ?? ''}</dd>
        {#if locked.instruction}
          <dt class="opacity-80">{VOICE_WORDS.style}</dt>
          <dd class="m-0">{locked.instruction}</dd>
        {/if}
      </dl>
    </section>
  {:else}
    <VoicePicker {catalog} {model} />
  {/if}

  {#if isChecking(activeSpec)}
    <p class="preset-tonal rounded-base px-3 py-2" role="status">{VOICE_WORDS.checkingLocal}</p>
  {:else if localNotReady(activeSpec, activeModel)}
    <p class="preset-tonal-warning rounded-base px-3 py-2" role="status">
      {localNotReadyText(activeModel, catalog)} <a href="/tools" class="underline font-medium">{VOICE_WORDS.openLocalTools}</a>
    </p>
  {/if}

  {#if audition && !locked && !busy}
    <AuditionStrip ctl={audition} {catalog} primary={false} collapsible={true} />
  {/if}

  {#if warningLines.length > 0}
    <div class="preset-tonal-warning rounded-base px-3 py-2 space-y-1 text-sm" role="status">
      {#each warningLines as line (line)}
        <p>{line}</p>
      {/each}
    </div>
  {/if}

  {#if unavailable}
    <p class="text-error-950-50" role="status">{VOICE_WORDS.unavailable}</p>
  {:else if cost}
    <p>{costLine(cost.scenes, cost.characters, isLocal(activeSpec), activeModel)}</p>
  {/if}
  {#if busy}
    <p role="status">{VOICE_WORDS.busy}</p>
  {/if}
  <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" onclick={onpress} disabled={!canPress}>
    {#if preparing}
      <LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Preparing...
    {:else}
      <Mic size={16} aria-hidden="true" />{VOICE_WORDS.next}
    {/if}
  </button>
</div>
