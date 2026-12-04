<script lang="ts">
  import PageHeader from '$lib/components/PageHeader.svelte';
  // The running view for packing: a title and an indeterminate bar (pack is short and free, and has no Cancel).
  import { Progress } from '@skeletonlabs/skeleton-svelte';
  import { PANEL } from '$lib/shell/surfaces';

  let { title }: { title: string } = $props();
</script>

<PageHeader {title} />
<section class={PANEL}>
  <Progress value={null}>
    <Progress.Track class="bg-surface-400-600" aria-label={title}>
      <Progress.Range />
    </Progress.Track>
  </Progress>
</section>
