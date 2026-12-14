<script lang="ts">
  import PageHeader from '$lib/components/PageHeader.svelte';
  import LoaderCircle from '@lucide/svelte/icons/loader-circle';
  import Save from '@lucide/svelte/icons/save';
  import { lineRange } from '$lib/script/pure';
  import { SAMPLE_SCRIPT } from '$lib/script/sample';
  import type { ScriptModel } from '$lib/script/script.svelte';
  import ProblemList from './ProblemList.svelte';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';

  let { model }: { model: ScriptModel } = $props();

  let box = $state<HTMLTextAreaElement>();
  let picker = $state<HTMLInputElement>();

  const empty = $derived(model.text.trim() === '');
  const indicator = $derived(
    model.justSaved ? 'Saved' : model.dirty ? 'Changes not saved' : model.text !== '' ? 'Saved' : ''
  );

  async function chosen() {
    const file = picker?.files?.[0];
    if (file) await model.upload(file);
    if (picker) picker.value = ''; // so the same file can be chosen again
  }

  /** Pixel offset of the top of the line starting at `start`, measured on an off-screen copy of the box. */
  function offsetOf(area: HTMLTextAreaElement, start: number): number {
    const style = getComputedStyle(area);
    const top = parseFloat(style.paddingTop);
    if (start === 0) return top;
    const probe = area.cloneNode(false) as HTMLTextAreaElement;
    probe.removeAttribute('id');
    probe.value = area.value.slice(0, start - 1);
    Object.assign(probe.style, {
      position: 'absolute',
      visibility: 'hidden',
      left: '-9999px',
      height: '0',
      minHeight: '0',
      maxHeight: 'none',
      boxSizing: 'content-box',
      overflow: 'hidden',
      width: `${area.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight)}px`
    });
    area.parentElement?.appendChild(probe);
    const above = probe.scrollHeight - parseFloat(style.paddingBottom);
    probe.remove();
    return above;
  }

  /** Select line `line` of the text in the box and scroll it into view. */
  function showLine(line: number): void {
    if (!box) return;
    const { start, end } = lineRange(box.value, line);
    box.focus();
    box.setSelectionRange(start, end);
    box.scrollTop = Math.max(0, offsetOf(box, start) - box.clientHeight / 3);
  }
</script>

<svelte:window
  onkeydown={(event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 's') {
      event.preventDefault();
      if (model.dirty && !model.greyed) void model.save();
    }
  }}
/>

<PageHeader title="Script" aside="script.md">
  {#snippet actions()}
    <input
      bind:this={picker}
      type="file"
      accept=".md,.markdown,.txt,text/plain,text/markdown"
      hidden
      onchange={chosen}
    />
    <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => picker?.click()}>Upload file</button>
    <!-- One orange button per screen: Save is the primary only while there are changes to save; once saved, the
         primary is "Next: Voice" below and Save is a quiet (disabled) tonal button. -->
    {#if model.saving}
      <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" disabled>
        <LoaderCircle size={16} class="animate-spin shrink-0" aria-hidden="true" />Saving...
      </button>
    {:else}
      <button type="button" class="btn {model.dirty ? 'preset-filled-primary-500' : 'preset-tonal'} {FOCUS_RING}" onclick={() => model.save()} disabled={model.greyed || !model.dirty}><Save size={16} aria-hidden="true" />Save</button>
    {/if}
    <span class="min-w-32 {model.dirty && !model.justSaved ? 'text-warning-950-50' : 'text-success-950-50'}" role="status">{indicator}</span>
  {/snippet}
</PageHeader>

<div class="space-y-4">
  {#if empty}
    <div class="flex flex-wrap items-center gap-3">
      <p class="opacity-70">
        Paste your script here or upload a file. New to the format?
        <a class="underline text-primary-950-50" href="/guide" target="_blank" rel="noopener">Read the script guide</a>.
      </p>
      <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={() => model.loadSample(SAMPLE_SCRIPT)}>Load sample script</button>
    </div>
  {/if}
  {#if model.note}
    <p class="preset-tonal-warning rounded-base px-3 py-2">{model.note}</p>
  {/if}
  {#if model.uploadError}
    <p class="text-error-950-50" role="alert">{model.uploadError}</p>
  {/if}
  {#if model.saveError}
    <p class="text-error-950-50" role="alert">{model.saveError}</p>
  {/if}

  <div class={PANEL}>
    <textarea
      bind:this={box}
      class="textarea h-[28rem] w-full resize-y font-mono text-[0.95rem] leading-normal"
      aria-label="Script text"
      rows="20"
      value={model.text}
      oninput={(event) => model.edit(event.currentTarget.value)}
    ></textarea>

    <ProblemList
      check={model.check}
      checkError={model.checkError}
      checking={model.checking}
      {empty}
      onShowLine={showLine}
    />
  </div>
</div>
