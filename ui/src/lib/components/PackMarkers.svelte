<script lang="ts">
  import Clapperboard from '@lucide/svelte/icons/clapperboard';
  import FileSpreadsheet from '@lucide/svelte/icons/file-spreadsheet';
  import Package from '@lucide/svelte/icons/package';
  // The Pack screen's cards, markers status and Pack button (the page renders the header, and the done card above these once packed) (owner ruling 6, WS57): two cards for what the one Pack action makes (the Resolve
  // timeline, and the audio plus spreadsheet for any editor), the markers status and the one Pack button (Pack never aligns; the status points to Review).
  // Wording is in PACK_WORDS; the page decides `canPack` and whether the button is the screen's primary.
  import { PACK_WORDS } from '$lib/pack/words';
  import { FOCUS_RING, PANEL } from '$lib/shell/surfaces';

  let {
    markersText,
    canPack,
    primary = true,
    again = false,
    onpack
  }: {
    markersText: string;
    canPack: boolean;
    primary?: boolean;
    /** True once packed: the button reads "Pack again" (WS57 slice I). */
    again?: boolean;
    onpack: () => void;
  } = $props();
</script>

<div class="space-y-4">
  <div class="grid grid-cols-2 gap-4">
    <section class={PANEL}>
      <h2 class="h5 flex items-center gap-2"><Clapperboard size={20} aria-hidden="true" />{PACK_WORDS.timelineCard}</h2>
      <p>{PACK_WORDS.timelineCardText}</p>
      <p>{PACK_WORDS.markersIntro}</p>
      <ul class="list-disc pl-6">
        <li>{PACK_WORDS.sceneMarkers} &ndash; {PACK_WORDS.alwaysIncluded}</li>
        <li>{PACK_WORDS.markersLabel} &ndash; {markersText}</li>
      </ul>
      <p class="text-sm opacity-80">{PACK_WORDS.lineHint}</p>
    </section>
    <section class={PANEL}>
      <h2 class="h5 flex items-center gap-2"><FileSpreadsheet size={20} aria-hidden="true" />{PACK_WORDS.spreadsheetCard}</h2>
      <p>{PACK_WORDS.spreadsheetCardText}</p>
    </section>
  </div>
  <div class="flex flex-wrap gap-2">
    <button type="button" class="btn {primary ? 'preset-filled-primary-500' : 'preset-tonal'} {FOCUS_RING}" onclick={onpack} disabled={!canPack}><Package size={16} aria-hidden="true" />{again ? PACK_WORDS.packAgain : PACK_WORDS.packButton}</button>
  </div>
</div>
