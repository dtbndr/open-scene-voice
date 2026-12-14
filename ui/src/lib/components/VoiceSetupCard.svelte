<script lang="ts">
  import { PANEL } from '$lib/shell/surfaces';
</script>

<section class={PANEL} aria-label="Voice setup">
  <h2 class="h6">Set up a voice</h2>
  <p class="text-sm opacity-80">
    Free offline voices run on this computer with no API key, or you can add a hosted provider key.
  </p>
  <div class="flex flex-wrap items-center gap-2">
    <a href="/tools" class="btn preset-tonal">Set up local voices</a>
    <a href="/keys" class="btn preset-tonal">Add API keys</a>
    <a href="/try" class="btn preset-tonal">Try a voice</a>
  </div>
</section>
