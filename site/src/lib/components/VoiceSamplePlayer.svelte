<script lang="ts">
  import { onDestroy, untrack } from 'svelte';
  import { Slider } from '@skeletonlabs/skeleton-svelte';
  import ListMusic from '@lucide/svelte/icons/list-music';
  import Pause from '@lucide/svelte/icons/pause';
  import Play from '@lucide/svelte/icons/play';
  import SkipBack from '@lucide/svelte/icons/skip-back';
  import SkipForward from '@lucide/svelte/icons/skip-forward';
  import Volume2 from '@lucide/svelte/icons/volume-2';
  import VolumeX from '@lucide/svelte/icons/volume-x';
  import {
    createVoicePlayer,
    mediaCoordinator,
    type MediaCoordinator
  } from '$lib/player.svelte';
  import { SCENES, VOICES, formatTime, sceneTimeRange } from '$lib/samples';

  let {
    coordinator = mediaCoordinator
  }: {
    coordinator?: MediaCoordinator;
  } = $props();

  const player = createVoicePlayer(untrack(() => coordinator));
  let audioEl = $state<HTMLAudioElement | undefined>(undefined);
  let activeSrc = '';
  let syncedRevision = -1;
  let playRequestId = 0;

  function isAbortError(err: unknown): boolean {
    return (
      (err instanceof Error && err.name === 'AbortError') ||
      (typeof err === 'object' &&
        err !== null &&
        'name' in err &&
        (err as { name?: unknown }).name === 'AbortError')
    );
  }

  $effect(() => {
    const el = audioEl;
    if (!el) return;
    el.volume = player.volume;
  });

  $effect(() => {
    const el = audioEl;
    const loaded = player.loaded;
    const playing = player.playing;
    const nextPath = player.audioPath;
    const revision = player.clipRevision;

    if (!el || !loaded) return;

    if (activeSrc !== nextPath || syncedRevision !== revision) {
      syncedRevision = revision;
      if (activeSrc !== nextPath) {
        activeSrc = nextPath;
        el.src = nextPath;
      }
      el.currentTime = 0;
    }

    if (playing) {
      const requestId = ++playRequestId;
      const promise = el.play();
      if (promise && typeof promise.catch === 'function') {
        promise.catch((err) => {
          if (requestId !== playRequestId || isAbortError(err)) return;
          player.pause();
        });
      }
    } else {
      ++playRequestId;
      if (!el.paused) {
        el.pause();
      }
    }
  });

  onDestroy(() => {
    if (audioEl && !audioEl.paused) {
      audioEl.pause();
    }
    player.destroy();
  });

  function handleTimeUpdate(): void {
    const el = audioEl;
    if (!el) return;
    const dur = Number.isFinite(el.duration) && el.duration > 0 ? el.duration : undefined;
    player.updateTime(el.currentTime, dur);
  }

  function handleSeek(nextSec: number): void {
    player.seek(nextSec);
    if (audioEl && player.loaded) {
      audioEl.currentTime = player.currentTimeSec;
    }
  }

  function handlePrevious(): void {
    const prevSceneBefore = player.sceneIndex;
    player.previousScene();
    if (audioEl && player.sceneIndex === prevSceneBefore) {
      audioEl.currentTime = 0;
    }
  }

  function handleVolumeChange(nextPct: number): void {
    player.setVolume(nextPct / 100);
  }

  const seekValue = $derived([
    Math.min(Math.max(player.currentTimeSec, 0), Math.max(player.durationSec, 1))
  ]);
  const volumeValue = $derived([Math.round(player.volume * 100)]);
</script>

<section
  class="space-y-6 rounded-container border border-surface-200-800 bg-white/50 p-5 dark:border-surface-700 dark:bg-surface-900/80 sm:p-6"
  aria-label="Interactive 5-voice, 5-scene audio sample player"
>
  <audio
    bind:this={audioEl}
    preload="none"
    ontimeupdate={handleTimeUpdate}
    onended={() => player.onEnded()}
  ></audio>

  <div class="grid gap-6 lg:grid-cols-[17rem_minmax(0,1fr)]">
    <!-- 5-voice selector -->
    <div class="space-y-3">
      <div class="flex items-baseline justify-between">
        <p class="font-mono text-xs uppercase tracking-wider text-surface-700 dark:text-surface-400">Pick a voice</p>
        <span class="font-mono text-xs tabular-nums text-surface-700 dark:text-surface-400">
          {player.voice.name} · {formatTime(player.voice.totalSec)}
        </span>
      </div>

      <ul class="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-1" role="list">
        {#each VOICES as voice, index (voice.id)}
          {@const selected = index === player.voiceIndex}
          <li>
            <button
              type="button"
              class="btn w-full justify-between rounded-container border px-3.5 py-2.5 text-left transition {selected
                ? 'border-primary-600 bg-primary-500/15 text-surface-950 dark:border-primary-500 dark:bg-primary-500/15 dark:text-surface-50'
                : 'border-surface-200 bg-white/70 text-surface-900 hover:border-surface-400 hover:bg-white dark:border-surface-700 dark:bg-surface-950/60 dark:text-surface-200 dark:hover:border-surface-500 dark:hover:bg-surface-800/70'}"
              aria-pressed={selected}
              onclick={() => player.selectVoice(voice.id)}
            >
              <span class="min-w-0">
                <span class="block text-sm font-semibold leading-tight">{voice.name}</span>
                <span class="block truncate text-xs text-surface-700 dark:text-surface-400">
                  {voice.style}, {voice.accent}
                </span>
              </span>
              <span class="shrink-0 font-mono text-xs tabular-nums text-surface-700 dark:text-surface-400">
                {formatTime(voice.totalSec)}
              </span>
            </button>
          </li>
        {/each}
      </ul>

      <button
        type="button"
        class="btn w-full justify-center gap-2 rounded-container border text-sm {player.compareMode
          ? 'preset-filled-primary-500 border-transparent'
          : 'border-dashed border-surface-400 bg-transparent text-surface-900 hover:border-primary-600 hover:bg-primary-500/10 dark:border-surface-600 dark:text-surface-200 dark:hover:border-primary-500'}"
        aria-pressed={player.compareMode}
        onclick={() => player.startCompare()}
      >
        <ListMusic size={16} aria-hidden="true" />
        <span>Play scene 1 in every voice</span>
      </button>
    </div>

    <!-- Synced script reader + player controls -->
    <div class="flex flex-col justify-between gap-5">
      <article
        class="flex-1 rounded-container border border-surface-200 bg-white/80 p-5 dark:border-surface-700 dark:bg-surface-950/80"
        aria-live="polite"
      >
        <div class="mb-2 flex flex-wrap items-center justify-between gap-2 font-mono text-xs text-surface-700 dark:text-surface-400">
          <span>Script · Scene {player.scene.number} of {SCENES.length}</span>
          <span>
            {player.voice.name} · {player.voice.style}, {player.voice.accent}
          </span>
        </div>
        <h3 class="h5 mb-3 text-surface-950-50">{player.scene.title}</h3>
        <p class="text-base leading-relaxed">
          {#each player.scene.words as word, index (index)}<span
              class="transition-colors duration-150 {index < player.highlightedWords
                ? 'text-surface-950 dark:text-surface-50'
                : player.loaded
                  ? 'text-surface-500 dark:text-surface-400'
                  : 'text-surface-800 dark:text-surface-300'}"
              >{word}{#if index < player.scene.words.length - 1}{' '}{/if}</span
            >{/each}
        </p>
      </article>

      <!-- Player transport and Skeleton Sliders -->
      <div
        class="space-y-3 rounded-container border border-surface-200 bg-white/80 p-4 dark:border-surface-700 dark:bg-surface-950/90"
        role="region"
        aria-label="Audio playback controls"
      >
        <div class="flex flex-wrap items-center justify-between gap-4">
          <div class="flex min-w-0 items-center gap-3">
            <img
              src={player.scene.imagePath}
              alt=""
              width="48"
              height="48"
              class="h-12 w-12 shrink-0 rounded-base object-cover"
            />
            <div class="min-w-0">
              <p class="truncate text-sm font-semibold text-surface-950-50">{player.scene.title}</p>
              <p class="truncate text-xs text-surface-700 dark:text-surface-400">
                {player.voice.name} · {player.voice.style}, {player.voice.accent}
              </p>
            </div>
          </div>

          <div class="flex items-center gap-2">
            <button
              type="button"
              class="btn-icon preset-outlined-surface-500"
              aria-label="Previous scene"
              onclick={handlePrevious}
            >
              <SkipBack size={16} aria-hidden="true" />
            </button>
            <button
              type="button"
              class="btn-icon preset-filled-primary-500"
              aria-label={player.playing ? 'Pause' : 'Play'}
              onclick={() => player.togglePlay()}
            >
              {#if player.playing}
                <Pause size={18} aria-hidden="true" />
              {:else}
                <Play size={18} aria-hidden="true" />
              {/if}
            </button>
            <button
              type="button"
              class="btn-icon preset-outlined-surface-500"
              aria-label="Next scene"
              disabled={player.sceneIndex >= SCENES.length - 1}
              onclick={() => player.nextScene()}
            >
              <SkipForward size={16} aria-hidden="true" />
            </button>
          </div>
        </div>

        <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:gap-4">
          <div class="flex flex-1 items-center gap-3">
            <Slider
              class="flex-1"
              value={seekValue}
              min={0}
              max={Math.max(player.durationSec, 1)}
              step={0.1}
              disabled={!player.loaded}
              aria-label={['Seek within scene']}
              onValueChange={(details) => handleSeek(details.value[0] ?? 0)}
            >
              <Slider.Control>
                <Slider.Track>
                  <Slider.Range />
                </Slider.Track>
                <Slider.Thumb index={0}>
                  <Slider.HiddenInput />
                </Slider.Thumb>
              </Slider.Control>
            </Slider>
            <span class="shrink-0 font-mono text-xs tabular-nums text-surface-800 dark:text-surface-300">
              {formatTime(player.currentTimeSec)} / {formatTime(player.durationSec)}
            </span>
          </div>

          <div class="flex w-full items-center gap-2 sm:w-36">
            {#if player.volume === 0}
              <VolumeX size={16} class="shrink-0 text-surface-600 dark:text-surface-400" aria-hidden="true" />
            {:else}
              <Volume2 size={16} class="shrink-0 text-surface-800 dark:text-surface-300" aria-hidden="true" />
            {/if}
            <Slider
              class="flex-1"
              value={volumeValue}
              min={0}
              max={100}
              step={1}
              aria-label={['Volume']}
              onValueChange={(details) => handleVolumeChange(details.value[0] ?? 80)}
            >
              <Slider.Control>
                <Slider.Track>
                  <Slider.Range />
                </Slider.Track>
                <Slider.Thumb index={0}>
                  <Slider.HiddenInput />
                </Slider.Thumb>
              </Slider.Control>
            </Slider>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- 5-scene strip with progress bar -->
  <ol class="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-5" role="list">
    {#each SCENES as scene (scene.index)}
      {@const isCurrent = player.loaded && scene.index === player.sceneIndex}
      {@const range = sceneTimeRange(player.voice, scene.index)}
      <li>
        <button
          type="button"
          class="group relative flex h-full w-full flex-col overflow-hidden rounded-container border text-left transition {isCurrent
            ? 'border-primary-600 bg-white ring-1 ring-primary-500/60 dark:border-primary-500 dark:bg-surface-800/90'
            : 'border-surface-200 bg-white/70 hover:border-surface-400 hover:bg-white dark:border-surface-700 dark:bg-surface-950/70 dark:hover:border-surface-500 dark:hover:bg-surface-900'}"
          aria-current={isCurrent ? 'true' : undefined}
          aria-label="{player.voice.name}, {scene.title}, {Math.round(player.voice.durationsSec[scene.index])} seconds"
          onclick={() => player.selectScene(scene.index)}
        >
          <div class="relative h-24 w-full overflow-hidden bg-surface-950">
            <img
              src={scene.imagePath}
              alt=""
              width="720"
              height="540"
              loading="lazy"
              class="h-full w-full object-cover opacity-85 transition duration-300 group-hover:scale-105 group-hover:opacity-100"
            />
            {#if isCurrent}
              <span
                class="badge absolute top-2 right-2 font-mono text-[10px] uppercase {player.playing
                  ? 'preset-filled-success-500'
                  : 'bg-surface-950/80 text-surface-50'}"
              >
                {player.playing ? 'Playing' : 'Paused'}
              </span>
            {/if}
          </div>

          <div class="flex flex-1 flex-col gap-1 p-3">
            <span class="font-mono text-[11px] text-surface-700 dark:text-surface-400">
              Scene {String(scene.number).padStart(2, '0')}
            </span>
            <span class="text-sm font-semibold leading-snug text-surface-950-50">
              {scene.shortTitle}
            </span>
            <span class="mt-auto pt-1 font-mono text-xs tabular-nums text-surface-700 dark:text-surface-400">
              {formatTime(range.startSec)} – {formatTime(range.endSec)}
            </span>
          </div>

          <div class="h-1 w-full bg-surface-200 dark:bg-surface-800" aria-hidden="true">
            <div
              class="h-full bg-primary-500 transition-[width] duration-100"
              style:width="{isCurrent ? player.progress * 100 : 0}%"
            ></div>
          </div>
        </button>
      </li>
    {/each}
  </ol>
</section>
