<script lang="ts">
  let {
    task,
    volumes,
    profiles,
    status
  }: {
    task: string;
    volumes: string;
    profiles: string;
    status?: string;
  } = $props();
</script>

<div class="flex flex-wrap items-baseline justify-between gap-x-4">
  <span class="font-medium tabular-nums">{volumes}</span>
  {#if status}<span class="text-fg-muted first-letter:uppercase">{status}</span>{/if}
</div>
<div class="text-fg-muted">{task} / {profiles}</div>
