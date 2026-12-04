<script lang="ts">
  // The project shell: the step strip over every step page. It reads the shared detail store, which each page's own
  // mount fetch fills; it never fetches on a step change.
  import { onMount } from 'svelte';
  import { page } from '$app/state';
  import { api, isProjectId } from '$lib/api/client';
  import { jobs } from '$lib/app.svelte';
  import { ProjectDetailStore, provideDetailStore } from '$lib/project-detail.svelte';
  import { STEP_ORDER, stepStates, type StepId } from '$lib/steps/step-states';
  import ArrowRight from '@lucide/svelte/icons/arrow-right';
  import Check from '@lucide/svelte/icons/check';
  import Dot from '@lucide/svelte/icons/circle-dot';
  import Lock from '@lucide/svelte/icons/lock';

  let { children } = $props();

  const id = $derived(page.params.id ?? '');
  const store = new ProjectDetailStore({
    read: (project) => api.project(project),
    readMarks: (project) => api.marks(project).then((answer) => answer.ordinals),
    writeMark: (project, ordinal, sha256, marked) => api.setMark(project, ordinal, sha256, marked).then(() => undefined),
    listen: (handler) => jobs.listen(handler)
  });
  provideDetailStore(store);
  // Before the page's effects run, so a first write already finds its project current.
  $effect.pre(() => store.follow(id));
  onMount(() => store.start());
  const LABELS: Record<StepId, string> = { script: 'Script', voice: 'Voice', review: 'Review', pack: 'Pack' };
  const TAILS: Record<StepId, string> = { script: '', voice: '/voice', review: '/review', pack: '/pack' };

  // The beats page is parked: no step is current there.
  const current = $derived.by((): StepId | null => {
    const tail = page.url.pathname.replace(/\/$/, '').slice(`/projects/${encodeURIComponent(id)}`.length);
    return STEP_ORDER.find((step) => TAILS[step] === tail) ?? null;
  });
  const states = $derived(store.detail ? stepStates(store.detail, store.approvedSet) : null);

  type Look = 'unknown' | 'current' | 'done' | 'next' | 'open' | 'locked';
  const looks = $derived.by((): Record<StepId, Look> => {
    if (!states) {
      const unknown = (step: StepId): Look => (step === current ? 'current' : 'unknown');
      return { script: unknown('script'), voice: unknown('voice'), review: unknown('review'), pack: unknown('pack') };
    }
    // The first available step that is neither done nor current, wherever it sits (Review can be next while Pack is current).
    const nextStep = STEP_ORDER.find((step) => step !== current && states[step].available && !states[step].done);
    const look = (step: StepId): Look =>
      step === current ? 'current' : !states[step].available ? 'locked' : states[step].done ? 'done' : step === nextStep ? 'next' : 'open';
    return { script: look('script'), voice: look('voice'), review: look('review'), pack: look('pack') };
  });
  // Every look is the same pill, told apart by icon and fill (WS57 ruling 2), never by colour alone: done is tonal green
  // with a tick, current is a neutral fill with a ring and a dot (no second orange fill), next is a solid outline with an
  // arrow, open a lighter outline, locked is muted with a lock, unknown (detail not read yet) is muted with no icon.
  // Skeleton's Steps component is a linear wizard; the strip is navigation links with server-derived locks, so it stays
  // a list of links.
  type Icon = typeof Check | null;
  const MARK: Record<Look, Icon> = { unknown: null, current: Dot, done: Check, next: ArrowRight, open: null, locked: Lock };
  const SAYS: Record<Look, string> = { unknown: '', current: 'current', done: 'done', next: 'next', open: '', locked: 'locked' };
  // The current step keeps its own look, but a finished one still says so (the mark and the screen-reader text).
  const currentDone = (step: StepId): boolean => looks[step] === 'current' && states?.[step].done === true;
  const mark = (step: StepId): Icon => (currentDone(step) ? Check : MARK[looks[step]]);
  const says = (step: StepId): string => (currentDone(step) ? 'current, done' : SAYS[looks[step]]);
  const PILL = 'inline-flex items-center gap-1.5 rounded-full border-2 px-3.5 py-1 text-sm transition-colors';
  const CLASS: Record<Look, string> = {
    unknown: 'border-transparent opacity-60',
    current: 'border-transparent preset-filled-surface-200-800',
    done: 'border-transparent preset-tonal-success',
    next: 'border-surface-800-200 hover:preset-tonal',
    open: 'border-surface-400-600 hover:preset-tonal',
    locked: 'border-transparent opacity-50'
  };
  // Set off from the page background the strip sits on; change the offset colour if the strip moves onto a panel.
  const RING = 'ring-2 ring-offset-2 ring-offset-surface-50-950 ring-surface-950-50 font-semibold';
  const pill = (step: StepId): string => `${PILL} ${CLASS[currentDone(step) ? 'done' : looks[step]]} ${looks[step] === 'current' ? RING : ''}`;
</script>

{#if isProjectId(id)}
  <nav aria-label="Steps" class="mb-6">
    <ol class="flex flex-wrap items-center gap-2">
      {#each STEP_ORDER as step (step)}
        {@const Mark = mark(step)}
        <li>
          {#if looks[step] === 'locked' || looks[step] === 'unknown'}
            <span class={pill(step)} aria-disabled="true">
              {#if Mark}<Mark size={14} aria-hidden="true" />{/if}{LABELS[step]}{#if says(step)}<span class="sr-only"> ({says(step)})</span>{/if}
            </span>
          {:else}
            <a class={pill(step)} href={`/projects/${encodeURIComponent(id)}${TAILS[step]}`} aria-current={looks[step] === 'current' ? 'step' : undefined}>
              {#if Mark}<Mark size={14} aria-hidden="true" />{/if}{LABELS[step]}{#if says(step)}<span class="sr-only"> ({says(step)})</span>{/if}
            </a>
          {/if}
        </li>
      {/each}
    </ol>
  </nav>
{/if}

{@render children()}
