<script lang="ts">
  // Add-voice studio card with Upload audio, Record mic, and Design voice modes (WS79 slice C).
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import Mic from '@lucide/svelte/icons/mic';
  import Pause from '@lucide/svelte/icons/pause';
  import Play from '@lucide/svelte/icons/play';
  import Save from '@lucide/svelte/icons/save';
  import Sparkles from '@lucide/svelte/icons/sparkles';
  import Square from '@lucide/svelte/icons/square';
  import X from '@lucide/svelte/icons/x';
  import { Progress, SegmentedControl } from '@skeletonlabs/skeleton-svelte';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';
  import { takeSelectedFile, type VoiceAddMode, type VoicesController } from '$lib/voices/controller.svelte';

  let { ctl }: { ctl: VoicesController } = $props();

  const MODES: { id: VoiceAddMode; label: string }[] = [
    { id: 'upload', label: 'Upload audio' },
    { id: 'record', label: 'Record mic' },
    { id: 'design', label: 'Design voice' }
  ];

  function onFileChange(event: Event): void {
    const input = event.currentTarget as HTMLInputElement;
    void ctl.handleFile(takeSelectedFile(input));
  }
</script>

<section class={PANEL} aria-labelledby="voice-add-heading">
  <div class="flex flex-wrap items-center justify-between gap-3">
    <h2 id="voice-add-heading" class="h5">Add a voice</h2>
    <SegmentedControl
      value={ctl.mode}
      onValueChange={(details) => {
        if (details.value) ctl.setMode(details.value as VoiceAddMode);
      }}
    >
      <SegmentedControl.Label class="sr-only">Voice creation mode</SegmentedControl.Label>
      <SegmentedControl.Control class="flex-wrap">
        <SegmentedControl.Indicator />
        {#each MODES as item (item.id)}
          <SegmentedControl.Item value={item.id} class="btn-sm">
            <SegmentedControl.ItemText>{item.label}</SegmentedControl.ItemText>
            <SegmentedControl.ItemHiddenInput />
          </SegmentedControl.Item>
        {/each}
      </SegmentedControl.Control>
    </SegmentedControl>
  </div>

  {#if ctl.mode === 'upload'}
    <div class="space-y-3">
      <div class="space-y-1">
        <label class="label-text text-sm font-medium" for="voice-upload-file">Reference audio clip (1.5–30 seconds)</label>
        <input
          id="voice-upload-file"
          type="file"
          class="input w-full"
          accept="audio/*,.wav,.mp3,.m4a,.ogg,.flac,.webm"
          onchange={onFileChange}
          disabled={ctl.uploading || ctl.saving}
        />
        <p class="text-xs opacity-75">Converted in your browser to mono 16-bit PCM WAV before saving.</p>
      </div>

      {#if ctl.uploading}
        <div class="space-y-1.5" role="status" aria-busy="true">
          <div class="flex items-center gap-2 text-sm opacity-80">
            <LoaderCircle size={15} class="animate-spin shrink-0 text-primary-500" aria-hidden="true" />
            <span>Decoding audio...</span>
          </div>
          <Progress value={null}>
            <Progress.Track class="bg-surface-400-600" aria-label="Decoding audio">
              <Progress.Range />
            </Progress.Track>
          </Progress>
        </div>
      {/if}

      {#if ctl.uploadError}
        <p class="text-sm text-error-950-50" role="alert">{ctl.uploadError}</p>
      {/if}

      {#if ctl.uploadClip}
        <div class="bg-surface-100-900 flex flex-wrap items-center justify-between gap-2 rounded-base px-3 py-2 text-sm">
          <div class="min-w-0 truncate">
            <span class="font-medium">{ctl.uploadFileName ?? 'Uploaded clip'}</span>
            <span class="ml-2 tabular-nums opacity-75">{ctl.uploadClip.durationS.toFixed(1)}s</span>
          </div>
          <div class="flex items-center gap-2">
            {#if ctl.isDraftPlaying}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => ctl.toggleDraftPlayback()}
              ><Pause size={15} aria-hidden="true" />Pause</button>
            {:else}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => ctl.toggleDraftPlayback()}
              ><Play size={15} aria-hidden="true" />Play preview</button>
            {/if}
            <button
              type="button"
              class="btn btn-sm preset-tonal {FOCUS_RING}"
              onclick={() => ctl.clearUpload()}
            ><X size={15} aria-hidden="true" />Clear</button>
          </div>
        </div>
      {/if}
    </div>
  {:else if ctl.mode === 'record'}
    <div class="space-y-3">
      {#if !ctl.recorder.supported}
        <p class="preset-tonal-warning rounded-base px-3 py-2 text-sm" role="status">
          Microphone recording is not supported in this browser. Switch to Upload audio instead.
        </p>
      {:else}
        <p class="text-sm opacity-80">Record a clean 1.5–30 second speech sample. Recording stops automatically at 30 seconds.</p>

        <div class="flex flex-wrap items-center gap-2">
          {#if ctl.recorder.state === 'recording'}
            <button
              type="button"
              class="btn preset-tonal {FOCUS_RING}"
              onclick={() => ctl.recorder.stop()}
            ><Square size={16} aria-hidden="true" />Stop recording</button>
            <button
              type="button"
              class="btn preset-tonal {FOCUS_RING}"
              onclick={() => ctl.recorder.cancel()}
            ><X size={16} aria-hidden="true" />Cancel</button>
            <span class="ml-auto text-sm tabular-nums opacity-80">{ctl.recorder.elapsedS.toFixed(1)}s / 30.0s</span>
          {:else if ctl.recorder.state === 'requesting'}
            <button
              type="button"
              class="btn preset-tonal {FOCUS_RING}"
              disabled
            ><LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Waiting for mic...</button>
          {:else if ctl.recorder.state === 'processing'}
            <button
              type="button"
              class="btn preset-tonal {FOCUS_RING}"
              disabled
            ><LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Processing...</button>
          {:else}
            <button
              type="button"
              class="btn preset-tonal {FOCUS_RING}"
              onclick={() => void ctl.recorder.start()}
              disabled={ctl.saving}
            ><Mic size={16} aria-hidden="true" />Start recording</button>
          {/if}
        </div>

        {#if ctl.recorder.state === 'recording'}
          <Progress value={Math.round(ctl.recorder.level * 100)} max={100}>
            <Progress.Track class="bg-surface-400-600" aria-label="Microphone input level">
              <Progress.Range />
            </Progress.Track>
          </Progress>
        {:else if ctl.recorder.state === 'processing'}
          <Progress value={null}>
            <Progress.Track class="bg-surface-400-600" aria-label="Encoding recorded audio">
              <Progress.Range />
            </Progress.Track>
          </Progress>
        {/if}

        {#if ctl.recorder.error}
          <p class="text-sm text-error-950-50" role="alert">{ctl.recorder.error}</p>
        {/if}

        {#if ctl.recorder.clip}
          <div class="bg-surface-100-900 flex flex-wrap items-center justify-between gap-2 rounded-base px-3 py-2 text-sm">
            <div>
              <span class="font-medium">Recorded sample</span>
              <span class="ml-2 tabular-nums opacity-75">{ctl.recorder.clip.durationS.toFixed(1)}s</span>
              {#if ctl.recorder.autoStopped}
                <span class="ml-2 text-xs opacity-75">(auto-stopped at 30s)</span>
              {/if}
            </div>
            <div class="flex items-center gap-2">
              {#if ctl.isDraftPlaying}
                <button
                  type="button"
                  class="btn btn-sm preset-tonal {FOCUS_RING}"
                  onclick={() => ctl.toggleDraftPlayback()}
                ><Pause size={15} aria-hidden="true" />Pause</button>
              {:else}
                <button
                  type="button"
                  class="btn btn-sm preset-tonal {FOCUS_RING}"
                  onclick={() => ctl.toggleDraftPlayback()}
                ><Play size={15} aria-hidden="true" />Play preview</button>
              {/if}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => {
                  ctl.stopPlayback();
                  ctl.recorder.clearClip();
                }}
              ><X size={15} aria-hidden="true" />Clear</button>
            </div>
          </div>
        {/if}
      {/if}
    </div>
  {:else}
    <div class="space-y-3">
      {#if ctl.design && !ctl.design.configured}
        <p class="preset-tonal-warning rounded-base px-3 py-2 text-sm" role="status">
          {ctl.design.problem ?? 'VoiceDesign needs a local-http server configured.'}
          <a href="/tools" class="ml-1 underline font-medium">Open Local tools</a>
        </p>
      {/if}

      <div class="space-y-1">
        <label class="label-text text-sm font-medium" for="voice-design-prompt">Voice description</label>
        <textarea
          id="voice-design-prompt"
          class="textarea w-full"
          rows="2"
          placeholder="Warm British documentary narrator, calm pacing, clear articulation"
          value={ctl.designPrompt}
          oninput={(e) => { ctl.designPrompt = e.currentTarget.value; }}
          disabled={ctl.designing || ctl.saving}
        ></textarea>
      </div>

      <div class="grid gap-3 sm:grid-cols-2">
        <div class="space-y-1">
          <label class="label-text text-sm font-medium" for="voice-design-text">Preview line (optional)</label>
          <input
            id="voice-design-text"
            type="text"
            class="input w-full"
            placeholder="Leave blank for default line"
            value={ctl.designText}
            oninput={(e) => { ctl.designText = e.currentTarget.value; }}
            disabled={ctl.designing || ctl.saving}
          />
        </div>
        <div class="space-y-1">
          <label class="label-text text-sm font-medium" for="voice-design-model">Model override (optional)</label>
          <input
            id="voice-design-model"
            type="text"
            class="input w-full"
            placeholder={ctl.design?.model ?? 'Server default model'}
            value={ctl.designModel}
            oninput={(e) => { ctl.designModel = e.currentTarget.value; }}
            disabled={ctl.designing || ctl.saving}
          />
        </div>
      </div>

      <div class="flex flex-wrap items-center gap-2">
        {#if ctl.designing}
          <button
            type="button"
            class="btn preset-tonal {FOCUS_RING}"
            disabled
          ><LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Generating preview...</button>
        {:else}
          <button
            type="button"
            class="btn preset-tonal {FOCUS_RING}"
            onclick={() => void ctl.generateDesign()}
            disabled={!ctl.canDesign}
          ><Sparkles size={16} aria-hidden="true" />Generate preview</button>
        {/if}
      </div>

      {#if ctl.designing}
        <Progress value={null}>
          <Progress.Track class="bg-surface-400-600" aria-label="Generating VoiceDesign preview">
            <Progress.Range />
          </Progress.Track>
        </Progress>
      {/if}

      {#if ctl.designError}
        <p class="text-sm text-error-950-50" role="alert">{ctl.designError}</p>
      {/if}

      {#if ctl.designPreview}
        <div class="bg-surface-100-900 flex flex-wrap items-center justify-between gap-2 rounded-base px-3 py-2 text-sm">
          <div>
            <span class="font-medium">Generated preview</span>
            <span class="ml-2 tabular-nums opacity-75">{ctl.designPreview.duration_s.toFixed(1)}s</span>
          </div>
          <div class="flex items-center gap-2">
            {#if ctl.isDraftPlaying}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => ctl.toggleDraftPlayback()}
              ><Pause size={15} aria-hidden="true" />Pause</button>
            {:else}
              <button
                type="button"
                class="btn btn-sm preset-tonal {FOCUS_RING}"
                onclick={() => ctl.toggleDraftPlayback()}
              ><Play size={15} aria-hidden="true" />Play preview</button>
            {/if}
            <button
              type="button"
              class="btn btn-sm preset-tonal {FOCUS_RING}"
              onclick={() => ctl.clearDesignPreview()}
            ><X size={15} aria-hidden="true" />Clear</button>
          </div>
        </div>
      {/if}
    </div>
  {/if}

  <div class="grid gap-3 pt-2 sm:grid-cols-2">
    <div class="space-y-1">
      <label class="label-text text-sm font-medium" for="voice-name">Name</label>
      <input
        id="voice-name"
        type="text"
        class="input w-full"
        placeholder="Warm Narrator"
        value={ctl.name}
        oninput={(e) => ctl.setName(e.currentTarget.value)}
        disabled={ctl.saving}
      />
    </div>
    <div class="space-y-1">
      <label class="label-text text-sm font-medium" for="voice-slug">Slug</label>
      <input
        id="voice-slug"
        type="text"
        class="input w-full font-mono text-sm"
        placeholder="warm-narrator"
        value={ctl.slug}
        oninput={(e) => ctl.setSlug(e.currentTarget.value)}
        disabled={ctl.saving}
      />
      {#if ctl.slugError}
        <p class="text-xs text-error-950-50" role="alert">{ctl.slugError}</p>
      {/if}
    </div>
  </div>

  <div class="space-y-1">
    <label class="label-text text-sm font-medium" for="voice-transcript">Reference transcript (optional)</label>
    <input
      id="voice-transcript"
      type="text"
      class="input w-full"
      placeholder="Exact words spoken in the clip (helps cloning accuracy)"
      value={ctl.transcript}
      oninput={(e) => ctl.setTranscript(e.currentTarget.value)}
      disabled={ctl.saving}
    />
  </div>

  <div class="flex flex-wrap items-center gap-3 pt-1">
    {#if ctl.saving}
      <button
        type="button"
        class="btn preset-filled-primary-500 {FOCUS_RING}"
        disabled
      ><LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Saving...</button>
    {:else}
      <button
        type="button"
        class="btn preset-filled-primary-500 {FOCUS_RING}"
        onclick={() => void ctl.saveVoice()}
        disabled={!ctl.canSave}
      ><Save size={16} aria-hidden="true" />Save voice</button>
    {/if}

    {#if ctl.saveNotice}
      <span class="text-sm text-success-950-50" role="status">{ctl.saveNotice}</span>
    {/if}
  </div>

  {#if ctl.saveError}
    <p class="text-sm text-error-950-50" role="alert">{ctl.saveError}</p>
  {/if}
</section>
