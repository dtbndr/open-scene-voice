<script lang="ts">
  import { Slider } from '@skeletonlabs/skeleton-svelte';
  import ChevronLeft from '@lucide/svelte/icons/chevron-left';
  import ChevronRight from '@lucide/svelte/icons/chevron-right';
  import CircleCheck from '@lucide/svelte/icons/circle-check';
  import Pause from '@lucide/svelte/icons/pause';
  import Play from '@lucide/svelte/icons/play';
  // The review screen's body (owner ruling 5, WS57): the scene list with each scene's state next to the player, the text
  // of the scene being played, Prev and Next, Sounds good and Redo. Choosing a scene in the list plays it and plays on through
  // the voiced scenes after it; Prev halts, Next autoplays after listening. The one shared player does the playing (Play/Pause
  // and a Skeleton Slider here), and the line it is speaking is lit in the text. A changed `nonce` (a finished redo) resets the ear-check.
  import type { AudioScene, AudioSettings } from '$lib/api/types';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';
  import { PROGRESS_WORDS } from '$lib/voice/flow';
  import {
    REVIEW_WORDS,
    formatClock,
    lineBadge,
    SCENE_LIST_WORDS,
    TEXT_NOT_CHECKED,
    sceneNotes,
    settingsLine,
    voicedText,
    type RedoState,
    type SceneState
  } from '$lib/voice/review';

  let {
    ordinal,
    entry,
    settings,
    nonce,
    scenes,
    hasPrevious,
    hasNext,
    redo,
    approved,
    primary = true,
    playing,
    position,
    duration,
    loaded,
    lines,
    lit,
    ontoggle,
    onseek,
    onselect,
    onprevious,
    onnext,
    onredo,
    onapprove
  }: {
    ordinal: number;
    entry: AudioScene | undefined;
    settings: AudioSettings | null | undefined;
    nonce: number;
    /** Every scene of the script in order, with its state for the list. */
    scenes: readonly { ordinal: number; state: SceneState }[];
    hasPrevious: boolean;
    hasNext: boolean;
    redo: RedoState;
    approved: boolean;
    /** False makes Sounds good tonal, for when the screen's one orange action is elsewhere (a failed redo, WS57 final). */
    primary?: boolean;
    /** This scene's audio is playing in the shared player. */
    playing: boolean;
    /** Playback time and scene length in ms; `loaded` is false until this scene has been played (the seek bar waits). */
    position: number;
    duration: number;
    loaded: boolean;
    /** The route's lines for this scene (null: show today's text, no highlight) and the index of the one being spoken. */
    lines: { text: string; start_ms: number | null; first_word_unheard?: boolean }[] | null;
    lit: number | null;
    ontoggle: () => void;
    onseek: (ms: number) => void;
    onselect: (ordinal: number) => void;
    onprevious: () => void;
    onnext: () => void;
    onredo: () => void;
    onapprove: () => void;
  } = $props();
  // "Played it and gave it an OK": the mark needs a play of this scene's audio in this visit.
  let played = $state(false);
  $effect(() => {
    void ordinal;
    void nonce;
    void entry?.sha256; // a changed version of this scene's audio is audio the user has not heard
    played = false;
  });
  $effect(() => {
    void ordinal; // read again after the reset above, so a scene that is already playing when it is chosen still counts
    void nonce;
    void entry?.sha256;
    if (playing) played = true; // the ear-check: this scene's audio played in this visit
  });
  // Keep the current scene's row inside the scrolling list. Only the list's own scrollTop moves (scrollIntoView could also
  // scroll the window), and only when the row is outside the list's visible area, so a first render with the row in view does nothing.
  let listEl = $state<HTMLUListElement>();
  $effect(() => {
    void ordinal;
    const row = listEl?.querySelector<HTMLElement>('[aria-current="true"]');
    if (!listEl || !row) return;
    const list = listEl.getBoundingClientRect();
    const box = row.getBoundingClientRect();
    if (box.top < list.top) listEl.scrollTop -= list.top - box.top;
    else if (box.bottom > list.bottom) listEl.scrollTop += box.bottom - list.bottom;
  });
  const text = $derived(voicedText(entry)?.trim() || null); // a plan body can start or end with a blank line
  const STATE_LABEL: Record<SceneState, string> = {
    approved: REVIEW_WORDS.approve,
    notVoiced: SCENE_LIST_WORDS.notVoiced,
    changed: SCENE_LIST_WORDS.changed,
    unmarked: SCENE_LIST_WORDS.unmarked
  };
  const STATE_CLASS: Record<SceneState, string> = {
    approved: 'preset-tonal-success',
    notVoiced: 'opacity-70',
    changed: 'preset-tonal-warning',
    unmarked: 'opacity-70'
  };
</script>

<!-- The nav sits out of the row sizing (absolute in its grid cell), so the scene section alone sets the row height and the list scrolls. -->
<div class="grid grid-cols-[16rem_minmax(0,1fr)] gap-6">
  <div class="relative min-h-64">
  <nav class="{PANEL} absolute inset-0 flex flex-col" aria-label={SCENE_LIST_WORDS.title}>
    <h2 class="h6 shrink-0">{SCENE_LIST_WORDS.title}</h2>
    <ul bind:this={listEl} class="min-h-0 flex-1 space-y-1 overflow-y-auto">
      {#each scenes as row (row.ordinal)}
        {@const current = row.ordinal === ordinal}
        <li>
          <button
            type="button"
            class="btn w-full justify-between {current ? 'preset-filled-surface-200-800 font-semibold' : 'hover:preset-tonal'} {FOCUS_RING}"
            aria-current={current ? 'true' : undefined}
            onclick={() => onselect(row.ordinal)}
          >
            <span>Scene {row.ordinal}</span>
            <span class="badge text-xs {STATE_CLASS[row.state]}">
              {#if row.state === 'approved'}<CircleCheck size={12} aria-hidden="true" />{/if}{STATE_LABEL[row.state]}
            </span>
          </button>
        </li>
      {/each}
    </ul>
  </nav>
  </div>
  <section class={PANEL}>
    <div class="flex items-baseline justify-between gap-4">
      <h2 class="h5">Scene {ordinal}</h2>
      {#if settings}
        <p class="text-sm opacity-80">{settingsLine(settings)}</p>
      {/if}
    </div>
    {#if entry?.voiced}
      <div class="flex items-center gap-3 rounded-container border border-surface-200-800 p-2">
        <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={ontoggle}>
          {#if playing}<Pause size={16} aria-hidden="true" />{PROGRESS_WORDS.pause}{:else}<Play size={16} aria-hidden="true" />{PROGRESS_WORDS.play}{/if}
        </button>
        <Slider
          class="flex-1"
          value={[loaded ? Math.min(Math.max(position, 0), Math.max(duration, 1)) : 0]}
          min={0}
          max={Math.max(duration, 1)}
          step={100}
          disabled={!loaded}
          aria-label={[REVIEW_WORDS.position]}
          onValueChange={(details) => onseek(details.value[0] ?? 0)}
        >
          <Slider.Control>
            <Slider.Track>
              <Slider.Range />
            </Slider.Track>
            <Slider.Thumb index={0} class={FOCUS_RING}>
              <Slider.HiddenInput />
            </Slider.Thumb>
          </Slider.Control>
        </Slider>
        <span class="shrink-0 text-xs tabular-nums opacity-70">
          {duration > 0 ? `${formatClock(loaded ? position : 0)} / ${formatClock(duration)}` : '0:00 / —'}
        </span>
      </div>
    {:else}
      <p>{REVIEW_WORDS.notVoiced}</p>
    {/if}
    <div class="flex flex-wrap items-center justify-between gap-2">
      <div class="flex flex-wrap items-center gap-2">
        {#if entry?.voiced}
          <button
            type="button"
            class="btn {approved ? 'preset-tonal-success' : primary ? 'preset-filled-primary-500' : 'preset-tonal'} {FOCUS_RING}"
            aria-pressed={approved}
            title={!approved && !played ? 'Play this scene first' : undefined}
            onclick={onapprove}
            disabled={!approved && !played}
          >{#if approved}✓&nbsp;{/if}{REVIEW_WORDS.approve}</button>
          {#if !approved && !played}
            <span class="self-center text-xs opacity-60">Play to enable</span>
          {/if}
        {/if}
        {#if redo !== 'hidden'}
          <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={onredo} disabled={redo === 'busy' || redo === 'aligning'}>{REVIEW_WORDS.redo}</button>
        {/if}
      </div>
      <div class="flex gap-2">
        <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={onprevious} disabled={!hasPrevious}
          ><ChevronLeft size={16} aria-hidden="true" />{REVIEW_WORDS.previous}</button
        >
        <button type="button" class="btn preset-tonal {FOCUS_RING}" onclick={onnext} disabled={!hasNext}
          >{REVIEW_WORDS.next}<ChevronRight size={16} aria-hidden="true" /></button
        >
      </div>
    </div>
    {#if redo === 'busy'}
      <p role="status">{REVIEW_WORDS.busy}</p>
    {/if}
    {#each sceneNotes(entry) as note (note)}
      <p class="preset-tonal-warning rounded-base px-3 py-2" role="status">{note}</p>
    {/each}
    {#if lines !== null}
      {#if entry?.text_matches === null}
        <p class="text-sm opacity-80">{TEXT_NOT_CHECKED}</p>
      {/if}
      <blockquote class="border-surface-300-700 max-w-prose border-l-4 pl-4">
        <p>
          {#each lines as line, index (index)}
            {@const badge = lineBadge(line)}
            {#if index > 0}{' '}{/if}<span
              class="rounded-base box-decoration-clone px-0.5 {index === lit ? 'preset-tonal-primary' : ''}"
              aria-current={index === lit ? 'true' : undefined}
              >{line.text}{#if badge !== null}{' '}<span class="badge preset-tonal-warning align-middle text-xs">{badge}</span>{/if}</span
            >
          {/each}
        </p>
      </blockquote>
    {:else if text !== null}
      {#if entry?.text_matches === null}
        <p class="text-sm opacity-80">{TEXT_NOT_CHECKED}</p>
      {/if}
      <blockquote class="border-surface-300-700 max-w-prose border-l-4 pl-4 whitespace-pre-line">{text}</blockquote>
    {/if}
  </section>
</div>
