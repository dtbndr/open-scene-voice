<script lang="ts">
  // The done card (WS57 slice I): rendered first once packed, one column per editor matching the two cards below. Show in
  // Finder is the screen's one primary unless the page passes primary=false (a stopped re-run, where Try again is the primary).
  import CircleCheck from '@lucide/svelte/icons/circle-check';
  import Clapperboard from '@lucide/svelte/icons/clapperboard';
  import Download from '@lucide/svelte/icons/download';
  import FileSpreadsheet from '@lucide/svelte/icons/file-spreadsheet';
  import FolderOpen from '@lucide/svelte/icons/folder-open';
  import { packZipUrl } from '$lib/api/client';
  import { PACK_WORDS } from '$lib/pack/words';
  import { DONE_PANEL, FOCUS_RING } from '$lib/shell/surfaces';

  let {
    projectId,
    timeline,
    canDownload,
    primary,
    onreveal
  }: { projectId: string; timeline: boolean; canDownload: boolean; primary: boolean; onreveal: () => void } = $props();

  // packZipUrl throws for an unusable project id: then there is no download to offer.
  const zipHref = $derived.by(() => {
    try {
      return packZipUrl(projectId);
    } catch {
      return null;
    }
  });
</script>

<section class="{DONE_PANEL} mb-4">
  <h2 class="h5 flex items-center gap-2"><CircleCheck size={28} class="text-success-800-200 shrink-0" aria-hidden="true" />{PACK_WORDS.doneText}</h2>
  <p class="font-mono">{projectId}/</p>
  <div class="grid {timeline ? 'grid-cols-2' : 'grid-cols-1'} gap-4">
    {#if timeline}
      <div class="space-y-2">
        <h3 class="h6 flex items-center gap-2"><Clapperboard size={20} aria-hidden="true" />{PACK_WORDS.doneResolve}</h3>
        <ul class="list-none pl-0 font-mono"><li>{PACK_WORDS.timelineFile}</li></ul>
        <ol class="list-decimal pl-6"><li>{PACK_WORDS.resolveStep}</li></ol>
      </div>
    {/if}
    <div class="space-y-2">
      <h3 class="h6 flex items-center gap-2"><FileSpreadsheet size={20} aria-hidden="true" />{PACK_WORDS.doneOther}</h3>
      <ul class="list-none pl-0 font-mono"><li>{PACK_WORDS.audioDir}</li><li>{PACK_WORDS.manifestFile}</li></ul>
      <p>{PACK_WORDS.otherStep}</p>
    </div>
  </div>
  <div class="flex flex-wrap items-center gap-2 pt-1">
    <button type="button" class="btn {primary ? 'preset-filled-primary-500' : 'preset-tonal'} {FOCUS_RING}" onclick={onreveal}><FolderOpen size={16} aria-hidden="true" />{PACK_WORDS.showInFinder}</button>
    {#if canDownload && zipHref}
      <a class="btn preset-tonal {FOCUS_RING}" href={zipHref} download data-sveltekit-reload><Download size={16} aria-hidden="true" />{PACK_WORDS.downloadZip}</a>
    {/if}
  </div>
</section>
