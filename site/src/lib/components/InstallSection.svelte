<script lang="ts">
  import { onDestroy } from 'svelte';
  import { SegmentedControl } from '@skeletonlabs/skeleton-svelte';
  import Check from '@lucide/svelte/icons/check';
  import Copy from '@lucide/svelte/icons/copy';
  import ExternalLink from '@lucide/svelte/icons/external-link';
  import Terminal from '@lucide/svelte/icons/terminal';
  import {
    INSTALL_STEPS,
    LOCAL_COMPANION_CALLOUT,
    SITE_NOTICES,
    type Platform
  } from '$lib/content';
  import { WHEEL_VERSION } from '$lib/links';

  let platform = $state<Platform>('unix');
  let copiedKey = $state<string | null>(null);
  let copyAnnouncement = $state('');
  let copyTimer: ReturnType<typeof setTimeout> | undefined;

  async function copyCommand(key: string, command: string, label: string): Promise<void> {
    try {
      if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(command);
        copiedKey = key;
        copyAnnouncement = `Copied ${label} command to clipboard.`;
        if (copyTimer) clearTimeout(copyTimer);
        copyTimer = setTimeout(() => {
          if (copiedKey === key) copiedKey = null;
        }, 2000);
      }
    } catch {
      copyAnnouncement = `Select and copy the ${label} command manually.`;
    }
  }

  onDestroy(() => {
    if (copyTimer) clearTimeout(copyTimer);
  });
</script>

<section id="install" class="scroll-mt-24 space-y-8" aria-labelledby="install-heading">
  <div class="flex flex-col gap-4 md:flex-row md:items-end md:justify-between">
    <div class="max-w-2xl space-y-2">
      <p class="font-mono text-xs uppercase tracking-wider text-primary-900 dark:text-primary-400">
        Install · v{WHEEL_VERSION}
      </p>
      <h2 id="install-heading" class="h2 text-surface-950-50">
        Install SceneVoice in 4 commands
      </h2>
      <p class="text-base text-surface-800 dark:text-surface-300">
        Paste these four commands into Terminal (macOS / Linux) or PowerShell (Windows,
        experimental). No Python, Node, or ffmpeg setup needed.
      </p>
    </div>

    <div class="shrink-0">
      <SegmentedControl
        value={platform}
        onValueChange={(details) => {
          if (details.value === 'unix' || details.value === 'windows') {
            platform = details.value;
          }
        }}
      >
        <SegmentedControl.Label class="sr-only">Operating system</SegmentedControl.Label>
        <SegmentedControl.Control class="rounded-container border border-surface-300 bg-white/70 p-1 dark:border-surface-700 dark:bg-surface-950">
          <SegmentedControl.Indicator class="rounded-base bg-primary-500" />
          <SegmentedControl.Item
            value="unix"
            class="px-3.5 py-1.5 text-sm font-medium"
          >
            <SegmentedControl.ItemText
              class="text-surface-800 data-[state=checked]:text-surface-950 dark:text-surface-300 dark:data-[state=checked]:text-surface-950"
            >
              Mac / Linux
            </SegmentedControl.ItemText>
            <SegmentedControl.ItemHiddenInput />
          </SegmentedControl.Item>
          <SegmentedControl.Item
            value="windows"
            class="px-3.5 py-1.5 text-sm font-medium"
          >
            <SegmentedControl.ItemText
              class="text-surface-800 data-[state=checked]:text-surface-950 dark:text-surface-300 dark:data-[state=checked]:text-surface-950"
            >
              Windows (PowerShell)
            </SegmentedControl.ItemText>
            <SegmentedControl.ItemHiddenInput />
          </SegmentedControl.Item>
        </SegmentedControl.Control>
      </SegmentedControl>
    </div>
  </div>

  <p class="sr-only" aria-live="polite">{copyAnnouncement}</p>

  <ol class="grid grid-cols-1 gap-4 md:grid-cols-2" role="list">
    {#each INSTALL_STEPS as step (step.number)}
      {@const command = step.commands[platform]}
      {@const key = `step-${step.number}`}
      {@const isCopied = copiedKey === key}
      <li class="flex min-w-0 flex-col justify-between gap-4 rounded-container border border-surface-200-800 bg-white/50 p-5 dark:border-surface-700 dark:bg-surface-900/80">
        <div class="min-w-0 space-y-3">
          <div class="flex items-center justify-between gap-3">
            <div class="flex min-w-0 items-center gap-2.5">
              <span
                class="flex h-7 w-7 shrink-0 items-center justify-center rounded-full bg-primary-500/15 font-mono text-xs font-semibold text-primary-950 ring-1 ring-primary-600/40 dark:text-primary-400 dark:ring-primary-500/40"
              >
                {step.number}
              </span>
              <h3 class="h5 text-surface-950-50">{step.title}</h3>
            </div>
            <span class="shrink-0 font-mono text-xs text-surface-700 dark:text-surface-400">{step.subtitle}</span>
          </div>

          <div class="flex min-w-0 items-start gap-2 rounded-base border border-surface-200 bg-white/85 p-3 dark:border-surface-800 dark:bg-surface-950">
            <pre class="min-w-0 flex-1 overflow-x-auto text-xs leading-relaxed text-surface-950 dark:text-surface-100 sm:text-sm"><code>{command}</code></pre>
            <button
              type="button"
              class="btn btn-sm shrink-0 gap-1.5 {isCopied
                ? 'preset-filled-success-500'
                : 'preset-outlined-surface-500'}"
              aria-label={`Copy Step ${step.number}: ${step.title}`}
              onclick={() => copyCommand(key, command, `Step ${step.number}`)}
            >
              {#if isCopied}
                <Check size={14} aria-hidden="true" />
                <span>Copied</span>
              {:else}
                <Copy size={14} aria-hidden="true" />
                <span>Copy</span>
              {/if}
            </button>
          </div>
        </div>

        <p class="text-sm text-surface-800 dark:text-surface-300">{step.note}</p>
      </li>
    {/each}
  </ol>

  <!-- Optional offline local companion callout -->
  <aside
    class="min-w-0 space-y-4 rounded-container border border-surface-200-800 bg-white/50 p-5 dark:border-surface-700 dark:bg-surface-950/80 sm:p-6"
    aria-label="Optional offline local companion"
  >
    <div class="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
      <div class="space-y-1.5">
        <div class="flex items-center gap-2 text-primary-800 dark:text-primary-400">
          <Terminal size={16} aria-hidden="true" />
          <h3 class="h5 text-surface-950-50">{LOCAL_COMPANION_CALLOUT.title}</h3>
        </div>
        <p class="max-w-3xl text-sm text-surface-800 dark:text-surface-300">{LOCAL_COMPANION_CALLOUT.summary}</p>
      </div>
      <div class="flex shrink-0 flex-wrap gap-2">
        <a
          href={LOCAL_COMPANION_CALLOUT.docsUrl}
          target="_blank"
          rel="noopener noreferrer"
          class="btn btn-sm preset-outlined-surface-500 gap-1.5"
        >
          <span>{LOCAL_COMPANION_CALLOUT.docsLabel}</span>
          <ExternalLink size={14} aria-hidden="true" />
        </a>
        <a
          href={SITE_NOTICES.githubUrl}
          target="_blank"
          rel="noopener noreferrer"
          class="btn btn-sm preset-outlined-surface-500 gap-1.5"
        >
          <span>GitHub</span>
          <ExternalLink size={14} aria-hidden="true" />
        </a>
      </div>
    </div>

    <div class="flex min-w-0 items-start gap-2 rounded-base border border-surface-200 bg-white/85 p-3 dark:border-surface-800 dark:bg-surface-900/90">
      <pre class="min-w-0 flex-1 overflow-x-auto text-xs leading-relaxed text-surface-950 dark:text-surface-100 sm:text-sm"><code>{LOCAL_COMPANION_CALLOUT.commands[platform]}</code></pre>
      <button
        type="button"
        class="btn btn-sm shrink-0 gap-1.5 {copiedKey === 'local-companion'
          ? 'preset-filled-success-500'
          : 'preset-outlined-surface-500'}"
        aria-label="Copy optional scenevoice-local install command"
        onclick={() =>
          copyCommand(
            'local-companion',
            LOCAL_COMPANION_CALLOUT.commands[platform],
            'scenevoice-local'
          )}
      >
        {#if copiedKey === 'local-companion'}
          <Check size={14} aria-hidden="true" />
          <span>Copied</span>
        {:else}
          <Copy size={14} aria-hidden="true" />
          <span>Copy</span>
        {/if}
      </button>
    </div>
  </aside>
</section>
