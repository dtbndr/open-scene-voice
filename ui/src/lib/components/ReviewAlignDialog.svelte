<script lang="ts">
  // The paid confirmation for timing lines (WS58 slice F), with the aligner choice and the estimate inside it. The page opens it by
  // phase; only its own confirm button posts, from the snapshot frozen when it opened (one per aligner, from one fresh read).
  // A radio switch only changes which frozen snapshot the button would post. Escape, a click outside and Back all end in
  // `ondismiss`; a close driven by the prop (after confirm, or a dismiss that already happened) does not. First focus is Back.
  import { Dialog, Portal } from '@skeletonlabs/skeleton-svelte';
  import { estimateLine } from '$lib/align/estimate';
  import type { ReviewAlign } from '$lib/align/review-align.svelte';
  import { ALIGN_WORDS } from '$lib/align/words';
  import { isLocalAligner } from '$lib/pack/rules';
  import { PACK_WORDS } from '$lib/pack/words';
  import { DIALOG_ACTIONS, DIALOG_BACKDROP, DIALOG_PANEL, DIALOG_POSITIONER, DIALOG_TITLE, FOCUS_RING } from '$lib/shell/surfaces';

  let { open, align }: { open: boolean; align: ReviewAlign } = $props();
  let back = $state<HTMLButtonElement>();
  const frozen = $derived(align.frozen);
  const choice = $derived(align.dialogChoice);
  const OPTIONS = [
    { value: 'local', label: PACK_WORDS.optionLocal, hint: PACK_WORDS.hintLocal },
    { value: 'local-http', label: PACK_WORDS.optionLocalHttp, hint: PACK_WORDS.hintLocalHttp },
    { value: 'openrouter', label: PACK_WORDS.optionOpenRouter, hint: PACK_WORDS.hintOpenRouter }
  ] as const;
</script>

<Dialog {open} initialFocusEl={() => back ?? null} onOpenChange={(details) => { if (!details.open && open) align.dismiss(); }}>
  <Portal>
    <Dialog.Backdrop class={DIALOG_BACKDROP} />
    <Dialog.Positioner class={DIALOG_POSITIONER}>
      <Dialog.Content class={DIALOG_PANEL}>
        <Dialog.Title class={DIALOG_TITLE}>{ALIGN_WORDS.dialogTitle}</Dialog.Title>
        {#if frozen}
          <fieldset class="space-y-3">
            <legend class="sr-only">{ALIGN_WORDS.dialogTitle}</legend>
            {#each OPTIONS as option (option.value)}
              {@const unavailable = isLocalAligner(option.value) && frozen.snapshots[option.value] === null}
              <label class="flex items-start gap-3">
                <input class="radio mt-1" type="radio" name="review-aligner" value={option.value} checked={choice === option.value} disabled={unavailable} onchange={() => align.choose(option.value)} />
                <span>
                  {option.label}<br />
                  <span class="text-sm opacity-80">{option.hint}</span>
                </span>
              </label>
            {/each}
          </fieldset>
          {#if frozen.snapshots.local === null && frozen.snapshots['local-http'] === null}
            <p class="text-sm" role="status">{align.rules?.localChecking ? ALIGN_WORDS.checking : PACK_WORDS.localNotReady}</p>
          {/if}
          {#if choice === 'openrouter'}
            <Dialog.Description>{estimateLine(frozen.markers)}. {ALIGN_WORDS.quota}</Dialog.Description>
          {/if}
        {/if}
        <div class={DIALOG_ACTIONS}>
          <button type="button" class="btn preset-tonal {FOCUS_RING}" bind:this={back} onclick={() => align.dismiss()}>{PACK_WORDS.back}</button>
          <button type="button" class="btn preset-filled-primary-500 {FOCUS_RING}" onclick={() => align.confirm()} disabled={align.snapshot === null}>{ALIGN_WORDS.alignButton}</button>
        </div>
      </Dialog.Content>
    </Dialog.Positioner>
  </Portal>
</Dialog>
