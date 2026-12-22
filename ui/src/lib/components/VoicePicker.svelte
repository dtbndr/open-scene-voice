<script lang="ts">
  // Shared provider/model/voice/delivery-style picker used by VoiceChoice and the Try page.
  import { SegmentedControl } from '@skeletonlabs/skeleton-svelte';
  import type { Catalog } from '$lib/api/types';
  import {
    OPENROUTER_CUSTOM_SENTINEL,
    VOICE_WORDS,
    cloningModeFor,
    customVoiceOptionLabel,
    customVoicesOf,
    freeFormKey,
    freeFormVoiceField,
    isLocal,
    isOpenRouterModelId,
    presetTabLabel,
    providerOf,
    radioModels,
    voicesForModel
  } from '$lib/voice/flow';
  import type { VoiceModel } from '$lib/voice/voice.svelte';
  import { PANEL } from '$lib/shell/surfaces';

  let {
    catalog,
    model
  }: {
    catalog: Catalog;
    model: VoiceModel;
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
  const modelVoices = $derived(voicesForModel(spec, model.modelId));
  const isCustomOpenRouter = $derived(model.modelId === OPENROUTER_CUSTOM_SENTINEL);
  const effectiveModelId = $derived(
    model.modelId === OPENROUTER_CUSTOM_SENTINEL && isOpenRouterModelId(model.resolvedModelId)
      ? model.resolvedModelId
      : model.modelId
  );
  const cloningMode = $derived(cloningModeFor(spec, effectiveModelId));
  const activeProviderMode = $derived(spec ? model.modeForProvider(spec.id) : 'preset');
  const customVoices = $derived(customVoicesOf(catalog));
  const usingCustomVoice = $derived(
    cloningMode === 'only' || (cloningMode === 'both' && activeProviderMode === 'clone')
  );
  const presetError = $derived(model.presetVoiceError(catalog));
  const customVoiceBlock = $derived(model.customVoiceBlockReason(catalog));
</script>

<fieldset class={PANEL}>
  <!-- float + full width keeps the legend inside the card instead of on its border -->
  <legend class="h6 float-left mb-3 w-full">{VOICE_WORDS.provider}</legend>
  <div class="clear-both grid grid-cols-2 gap-6">
    {#each groups as group (group.heading)}
      <fieldset class="space-y-2">
        <legend class="mb-2 text-sm font-semibold opacity-80">{group.heading}</legend>
        {#each group.radios as radio (radio.id)}
          <label class="flex cursor-pointer items-center gap-2 rounded px-1.5 py-0.5 hover:preset-tonal">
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
    {#if isCustomOpenRouter}
      <label for="openrouter-model-id">{VOICE_WORDS.openRouterModelId}</label>
      <input
        id="openrouter-model-id"
        class="input"
        type="text"
        autocomplete="off"
        spellcheck="false"
        maxlength="200"
        placeholder={VOICE_WORDS.openRouterModelIdPlaceholder}
        bind:value={model.customOpenRouterModel}
      />
      <p class="col-start-2 m-0 text-sm opacity-70">{VOICE_WORDS.openRouterModelIdHint}</p>
    {/if}
    {#if cloningMode === 'both' && spec !== null}
      <span class="text-sm">{VOICE_WORDS.voiceSource}</span>
      <SegmentedControl
        value={activeProviderMode}
        onValueChange={(details) => {
          if (details.value === 'preset' || details.value === 'clone') {
            model.setModeForProvider(spec.id, details.value, catalog);
          }
        }}
      >
        <SegmentedControl.Control>
          <SegmentedControl.Indicator />
          <SegmentedControl.Item value="preset" class="btn-sm">
            <SegmentedControl.ItemText>{presetTabLabel(spec.id)}</SegmentedControl.ItemText>
            <SegmentedControl.ItemHiddenInput />
          </SegmentedControl.Item>
          <SegmentedControl.Item value="clone" class="btn-sm">
            <SegmentedControl.ItemText>{VOICE_WORDS.clonedVoice}</SegmentedControl.ItemText>
            <SegmentedControl.ItemHiddenInput />
          </SegmentedControl.Item>
        </SegmentedControl.Control>
      </SegmentedControl>
    {/if}
    {#if usingCustomVoice}
      {#if customVoices.length > 0}
        <label for="voice-custom">{VOICE_WORDS.voice}</label>
        <div class="flex items-center gap-2">
          <select id="voice-custom" class="select flex-1" bind:value={model.customVoiceSlug}>
            {#each customVoices as voice (voice.slug)}
              <option value={voice.slug}>{customVoiceOptionLabel(voice, spec?.id ?? null)}</option>
            {/each}
          </select>
          <a href="/voices" class="anchor shrink-0 text-sm">{VOICE_WORDS.manageVoices}</a>
        </div>
        {#if customVoiceBlock === 'not_linked' || customVoiceBlock === 'out_of_sync'}
          <p class="col-start-2 m-0 text-sm text-error-600-400" role="alert">
            {customVoiceBlock === 'not_linked' ? VOICE_WORDS.elevenLabsVoiceNotLinked : VOICE_WORDS.elevenLabsVoiceOutOfSync}
            <a href="/voices" class="anchor ml-1">{VOICE_WORDS.openVoices}</a>
          </p>
        {/if}
      {:else}
        <span class="text-sm">{VOICE_WORDS.voice}</span>
        <p class="m-0 text-sm opacity-80">
          {VOICE_WORDS.noCustomVoices}
          <a href="/voices" class="anchor ml-1">{VOICE_WORDS.openVoices}</a>
        </p>
      {/if}
    {:else if spec && modelVoices === null}
      {@const field = freeFormVoiceField(spec.id, model.modelId)}
      {@const storageKey = freeFormKey(spec.id, model.modelId)}
      <label for="voice-id">{field.label}</label>
      <input
        id="voice-id"
        class="input"
        type="text"
        autocomplete="off"
        spellcheck="false"
        maxlength="1000"
        placeholder={field.placeholder}
        value={model.freeFormVoice(storageKey)}
        oninput={(e) => model.setFreeFormVoice(storageKey, e.currentTarget.value)}
      />
      {#if field.hint}
        <p class="col-start-2 m-0 text-sm opacity-70">{field.hint}</p>
      {/if}
      {#if presetError}
        <p class="col-start-2 m-0 text-sm text-error-600-400" role="alert">{presetError}</p>
      {/if}
    {:else}
      <label for="voice-name">{VOICE_WORDS.voice}</label>
      <select id="voice-name" class="select" bind:value={model.geminiVoice}>
        {#each modelVoices ?? [] as name (name)}
          <option value={name}>{name}</option>
        {/each}
      </select>
      {#if presetError}
        <p class="col-start-2 m-0 text-sm text-error-600-400" role="alert">{presetError}</p>
      {/if}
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
      {#if spec?.id === 'local_http' && usingCustomVoice}
        <p class="col-start-2 m-0 text-sm opacity-70">{VOICE_WORDS.localHttpCloneStyleHint}</p>
      {/if}
    {/if}
  </div>
</div>
