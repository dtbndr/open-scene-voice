<script lang="ts">
  import { PANEL } from '$lib/shell/surfaces';

  let copied = $state(false);

  async function copy(): Promise<void> {
    try {
      await navigator.clipboard.writeText('scenevoice web');
      copied = true;
    } catch {
      copied = false; // the command stays visible as text below
    }
  }
</script>

<main class="bg-surface-50-950 min-h-screen px-6 pt-16">
  <section class="mx-auto max-w-xl {PANEL}">
    <h1 class="h3">SceneVoice has stopped.</h1>
    <p>The terminal window was probably closed. Your work is saved in the SceneVoice folder in your Documents folder.</p>
    <p>To carry on: open a terminal, type <code class="code">scenevoice web</code> and press Enter.</p>
    <p>
      <button type="button" class="btn preset-tonal" onclick={copy}>Copy the command</button>
      {#if copied}<span role="status">Copied.</span>{/if}
    </p>
  </section>
</main>
