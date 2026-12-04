<script lang="ts">
  import ArrowRight from '@lucide/svelte/icons/arrow-right';
  /** The offer to carry on to the next step: a link styled as a button, so it is a real link for keyboard and screen
   * readers. Nothing navigates by itself; the caller shows it only when the step strip would let the person go there.
   * `primary` false makes it tonal, for a screen whose one orange action is elsewhere at the moment (Review, WS57 F). */
  let { href, label, primary = true }: { href: string; label: string; primary?: boolean } = $props();
</script>

<p class="mt-4"><a class="btn {primary ? 'preset-filled-primary-500' : 'preset-tonal'}" {href}>{label}<ArrowRight size={16} aria-hidden="true" /></a></p>
