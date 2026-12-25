<script lang="ts">
  import { page } from '$app/state';
  import { CopyButton } from '@voxel/kit';
  import { describeChain } from '@voxel/kit/failures';
  import { displayName } from '@voxel/kit/format';

  import { useRun } from '../run.svelte';

  const shown = useRun();
  const issues = $derived(shown.acquisition.issues);
  const target = $derived(Number(/^#issue-volume-([0-9]+)$/.exec(page.url.hash)?.[1]));
  let list: HTMLUListElement;

  $effect(() => {
    if (Number.isInteger(target)) list.querySelector('[data-target]')?.scrollIntoView({ block: 'nearest' });
  });
</script>

<section>
  <h2 class="mb-2 font-medium">Recorded issues</h2>
  <ul class="space-y-3 text-sm" bind:this={list}>
    {#each issues as group (group.level + ':' + group.message)}
      {@const targeted = group.volumes.has(target)}
      <li class="frame-tinted px-3 py-2.5 wrap-anywhere" data-target={targeted || undefined}>
        <span class={['font-medium', group.level === 'warning' ? 'text-warning-fg' : 'text-danger-fg']}
          >{displayName(group.level)}</span
        >
        <p class="mt-1">{group.message}</p>
        {#each group.diagnostics as { issue, volume }, j (j)}
          <div class="mt-1 min-w-0 text-fg-muted">
            <div class="flex flex-wrap items-center gap-x-2">
              {#if group.diagnostics.length > 1 && volume === undefined}<span>Run</span>{/if}
              <code class="text-xs">{issue.code}</code>
              <CopyButton label="Copy issue code" text={issue.code} />
            </div>
            {#if issue.loc.length}<p>{issue.loc.join(' › ')}</p>{/if}
            {#if issue.cause.length || issue.detail}
              <details open={targeted && volume === target} class="mt-1">
                <summary class="cursor-pointer hover:underline">Diagnostics</summary>
                {#if issue.cause.length}<p>{describeChain(issue.cause)}</p>{/if}
                {#if issue.detail}<pre class="mt-1 text-xs wrap-anywhere whitespace-pre-wrap">{issue.detail}</pre>{/if}
              </details>
            {/if}
            {#if volume !== undefined}
              <a class="mt-1 inline-block text-accent-fg hover:underline" href={shown.href('data', '#volume-' + volume)}
                >Inspect volume {volume}</a
              >
            {/if}
          </div>
        {/each}
      </li>
    {/each}
  </ul>
</section>
