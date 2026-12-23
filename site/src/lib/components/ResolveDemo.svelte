<script lang="ts">
  import { onMount } from 'svelte';
  import Volume2 from '@lucide/svelte/icons/volume-2';
  import VolumeX from '@lucide/svelte/icons/volume-x';
  import { mediaCoordinator, type MediaCoordinator } from '$lib/player.svelte';
  import { DEMO_POSTER_PATH, DEMO_VIDEO_PATH } from '$lib/samples';

  let {
    coordinator = mediaCoordinator,
    caption = 'DaVinci Resolve timeline import: five scene clips land on the Narration track with scene and line markers ready to edit.'
  }: {
    coordinator?: MediaCoordinator;
    caption?: string;
  } = $props();

  let videoEl = $state<HTMLVideoElement | undefined>(undefined);
  let soundOn = $state(false);
  let reducedMotion = $state(false);
  let showNativeControls = $state(true);
  let mounted = $state(false);

  function tryPlay(): void {
    const el = videoEl;
    if (!el) return;
    const promise = el.play();
    if (promise && typeof promise.catch === 'function') {
      promise.catch(() => {
        showNativeControls = true;
      });
    }
  }

  function setSound(nextOn: boolean): void {
    const el = videoEl;
    soundOn = nextOn;
    if (el) {
      el.muted = !nextOn;
    }
    if (nextOn) {
      coordinator.notifyDemoSoundOn();
      if (el && el.paused) {
        tryPlay();
      }
    } else {
      coordinator.notifyDemoSoundOff();
    }
  }

  function toggleSound(): void {
    setSound(!soundOn);
  }

  function handleVolumeChange(): void {
    const el = videoEl;
    if (!el) return;
    const unmutedAndPlaying = !el.muted && !el.paused;
    if (unmutedAndPlaying && !soundOn) {
      soundOn = true;
      coordinator.notifyDemoSoundOn();
    } else if (el.muted && soundOn) {
      soundOn = false;
      coordinator.notifyDemoSoundOff();
    }
  }

  function handleNativePlay(): void {
    const el = videoEl;
    if (el && !el.muted) {
      soundOn = true;
      coordinator.notifyDemoSoundOn();
    }
  }

  onMount(() => {
    mounted = true;
    const unsubMute = coordinator.onMuteDemo(() => {
      if (soundOn || (videoEl && !videoEl.muted)) {
        soundOn = false;
        if (videoEl) {
          videoEl.muted = true;
        }
      }
    });

    const prefersReduced =
      typeof window !== 'undefined' &&
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    reducedMotion = prefersReduced;
    if (prefersReduced) {
      showNativeControls = true;
      return () => {
        unsubMute();
      };
    }

    showNativeControls = false;
    let seen = false;
    let observer: IntersectionObserver | undefined;

    if (typeof IntersectionObserver !== 'undefined' && videoEl) {
      observer = new IntersectionObserver(
        (entries) => {
          const entry = entries[0];
          if (!entry || !videoEl) return;
          if (entry.isIntersecting) {
            seen = true;
            tryPlay();
          } else if (seen) {
            videoEl.pause();
            if (soundOn || !videoEl.muted) {
              setSound(false);
            }
          }
        },
        { threshold: 0.35 }
      );
      observer.observe(videoEl);
    } else {
      tryPlay();
    }

    return () => {
      observer?.disconnect();
      unsubMute();
    };
  });
</script>

<figure class="space-y-3">
  <div
    class="relative aspect-video overflow-hidden rounded-container border border-surface-300 bg-surface-950 shadow-xl dark:border-surface-700 dark:shadow-2xl"
  >
    <video
      bind:this={videoEl}
      class="block h-full w-full object-cover"
      src={DEMO_VIDEO_PATH}
      poster={DEMO_POSTER_PATH}
      muted={!soundOn}
      loop
      playsinline
      controls={showNativeControls}
      preload="metadata"
      onvolumechange={handleVolumeChange}
      onplay={handleNativePlay}
      aria-label="Screen demo: importing a scene pack into DaVinci Resolve with File, Import, Timeline. Five scene clips land on the Narration track with blue scene markers and green line markers, then the first scene plays with each line shown as a caption."
    ></video>

    {#if mounted && !reducedMotion && !showNativeControls}
      <button
        type="button"
        class="btn btn-sm absolute right-3 bottom-3 gap-2 rounded-full border backdrop-blur-md {soundOn
          ? 'preset-filled-primary-500 border-transparent'
          : 'border-surface-600 bg-surface-950/80 text-surface-50 hover:bg-surface-800/90'}"
        aria-pressed={soundOn}
        onclick={toggleSound}
      >
        {#if soundOn}
          <Volume2 size={16} aria-hidden="true" />
          <span>Sound off</span>
        {:else}
          <VolumeX size={16} aria-hidden="true" />
          <span>Sound on</span>
        {/if}
      </button>
    {/if}
  </div>

  {#if caption}
    <figcaption class="text-sm text-surface-800 dark:text-surface-300">
      {caption}
    </figcaption>
  {/if}
</figure>
