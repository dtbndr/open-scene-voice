<script lang="ts">
  import PageHeader from '$lib/components/PageHeader.svelte';
  import { SUBTITLES } from '$lib/shell/words';
  import Mic from '@lucide/svelte/icons/mic';
  // Screen 5: provider, voice, language, delivery style, the cost line and "Next: Generate". All strings are in
  // VOICE_WORDS (proposed wording). With `locked` (voice the rest) the settings are shown read-only from the record.
  import type { AudioSettings, Catalog } from '$lib/api/types';
  import { MODEL_LABELS, VOICE_WORDS, costLine, freeFormVoiceField, isChecking, isLocal, localNotReady, localNotReadyText, providerOf, radioModels, type VoiceMode } from '$lib/voice/flow';
  import type { VoiceModel } from '$lib/voice/voice.svelte';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';

  let {
    catalog,
    model,
    locked,
    modes,
    cost,
    canPress,
    busy,
    unavailable,
    onpress
  }: {
    catalog: Catalog;
    model: VoiceModel;
    locked: AudioSettings | null;
    modes: VoiceMode[];
    cost: { scenes: number; characters: number } | null;
    canPress: boolean;
    busy: boolean;
    unavailable: boolean;
    onpress: () => void;
  } = $props();

  // Owner ruling 3 (WS57): the radios sit under two headings, local models first, by what the catalog says each
  // provider is (never a fixed id list). One radio group throughout: every radio keeps the name "voice-model".
  const groups = $derived.by(() => {
    const all = radioModels(catalog);
    const local = all.filter((radio) => isLocal(providerOf(catalog, radio.id)));
    const keyed = all.filter((radio) => !isLocal(providerOf(catalog, radio.id)));
    return [
      { heading: VOICE_WORDS.groupLocal, radios: local },
      { heading: VOICE_WORDS.groupKey, radios: keyed }
    ].filter((group) => group.radios.length > 0);
  });
  const spec = $derived(providerOf(catalog, model.modelId));
  const activeModel = $derived(locked?.model || model.modelId);
  const activeSpec = $derived(providerOf(catalog, activeModel));
  const lockedModel = $derived(locked?.model ? (MODEL_LABELS[locked.model] ?? locked.model) : '');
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
        {#if locked.language}
          <dt class="opacity-80">{VOICE_WORDS.language}</dt>
          <dd class="m-0">{locked.language}</dd>
        {/if}
        {#if locked.instruction}
          <dt class="opacity-80">{VOICE_WORDS.style}</dt>
          <dd class="m-0">{locked.instruction}</dd>
        {/if}
      </dl>
    </section>
  {:else}
    <fieldset class={PANEL}>
      <!-- float + full width keeps the legend inside the card instead of on its border -->
      <legend class="h6 float-left mb-3 w-full">{VOICE_WORDS.provider}</legend>
      <div class="clear-both grid grid-cols-2 gap-6">
        {#each groups as group (group.heading)}
          <fieldset class="space-y-2">
            <legend class="mb-2 text-sm font-semibold opacity-80">{group.heading}</legend>
            {#each group.radios as radio (radio.id)}
              <label class="flex items-center gap-2">
                <input class="radio" type="radio" name="voice-model" value={radio.id} checked={model.modelId === radio.id} onchange={() => model.chooseModel(catalog, radio.id)} />
                {radio.label}
              </label>
            {/each}
          </fieldset>
        {/each}
      </div>
    </fieldset>

    <div class={PANEL}>
      <div class="grid grid-cols-[8rem_minmax(0,28rem)] items-center gap-x-3 gap-y-2">
        {#if spec && spec.voices === null}
          {@const field = freeFormVoiceField(spec.id)}
          <label for="voice-id">{field.label}</label>
          <input
            id="voice-id"
            class="input"
            type="text"
            autocomplete="off"
            spellcheck="false"
            maxlength="1000"
            value={model.freeFormVoice(spec.id)}
            oninput={(e) => model.setFreeFormVoice(spec.id, e.currentTarget.value)}
          />
          {#if field.hint}
            <p class="col-start-2 m-0 text-sm opacity-70">{field.hint}</p>
          {/if}
        {:else}
          <label for="voice-name">{VOICE_WORDS.voice}</label>
          <select id="voice-name" class="select" bind:value={model.geminiVoice}>
            {#each spec?.voices ?? [] as name (name)}
              <option value={name}>{name}</option>
            {/each}
          </select>
        {/if}
        {#if spec?.accepts_language}
          <label for="voice-language">{VOICE_WORDS.language}</label>
          <input id="voice-language" class="input" type="text" autocomplete="off" spellcheck="false" maxlength="1000" bind:value={model.language} />
        {/if}
        {#if spec?.accepts_instruction}
          <label for="voice-style">{VOICE_WORDS.style}</label>
          <input
            id="voice-style"
            class="input"
            type="text"
            autocomplete="off"
            maxlength="1000"
            placeholder={VOICE_WORDS.stylePlaceholder}
            bind:value={model.style}
          />
        {/if}
      </div>
    </div>
  {/if}

  {#if isChecking(activeSpec)}
    <p class="preset-tonal rounded-base px-3 py-2" role="status">{VOICE_WORDS.checkingLocal}</p>
  {:else if localNotReady(activeSpec, activeModel)}
    <p class="preset-tonal-warning rounded-base px-3 py-2" role="status">
      {localNotReadyText(activeModel)} <a href="/tools" class="underline font-medium">{VOICE_WORDS.openLocalTools}</a>
    </p>
  {/if}

  {#if unavailable}
    <p class="text-error-950-50" role="status">{VOICE_WORDS.unavailable}</p>
  {:else if cost}
    <p>{costLine(cost.scenes, cost.characters, isLocal(activeSpec), activeModel)}</p>
  {/if}
  {#if busy}
    <p role="status">{VOICE_WORDS.busy}</p>
  {/if}
  <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" onclick={onpress} disabled={!canPress}><Mic size={16} aria-hidden="true" />{VOICE_WORDS.next}</button>
</div>
