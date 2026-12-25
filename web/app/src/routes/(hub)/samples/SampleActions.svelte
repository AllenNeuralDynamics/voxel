<script lang="ts">
  import type { SampleDetail } from '$lib/api/generated';
  import { Button, copyText, DropdownMenu, toast } from '@voxel/kit';
  import { Copy, Ellipsis, Link, Pencil, Plus } from '@voxel/kit/icons';

  import { useSamples } from './directory.svelte';
  import { samplePath } from './navigation';

  let { sample }: { sample?: SampleDetail } = $props();
  const directory = useSamples();
  const room = $derived(directory.width / directory.rem);
  const foldNew = $derived(!!sample && room < 33);
  const foldEdit = $derived(room < 39);

  function create() {
    directory.dialog = { kind: 'new' };
  }

  async function copy(text: string, label: string) {
    if (await copyText(text)) toast.success(label + ' copied');
    else toast.error('Could not copy ' + label.toLowerCase());
  }
</script>

{#if sample}
  {@const current = sample}
  {#if !sample.archived_at && !foldEdit}
    <Button
      size="md"
      variant="secondary"
      class="text-base"
      onclick={() => (directory.dialog = { kind: 'edit', sample: current })}
    >
      <Pencil aria-hidden="true" class="size-4" />Edit
    </Button>
  {/if}
  <DropdownMenu.Root>
    <DropdownMenu.Trigger>
      {#snippet child({ props })}
        <Button {...props} size="icon" variant="secondary" aria-label="More sample actions" title="More sample actions">
          <Ellipsis aria-hidden="true" class="size-4" />
        </Button>
      {/snippet}
    </DropdownMenu.Trigger>
    <DropdownMenu.Content align="end" sideOffset={6} class="min-w-44">
      {#if foldNew}
        <DropdownMenu.Item onclick={create}><Plus aria-hidden="true" />New sample</DropdownMenu.Item>
        <DropdownMenu.Separator />
      {/if}
      {#if !sample.archived_at && foldEdit}
        <DropdownMenu.Item onclick={() => (directory.dialog = { kind: 'edit', sample: current })}>
          <Pencil aria-hidden="true" />Edit
        </DropdownMenu.Item>
      {/if}
      <DropdownMenu.Item onclick={() => copy(new URL(samplePath(current.id), location.origin).href, 'Link')}>
        <Link aria-hidden="true" />Copy link
      </DropdownMenu.Item>
      <DropdownMenu.Item onclick={() => copy(current.id, 'Sample ID')}>
        <Copy aria-hidden="true" />Copy sample ID
      </DropdownMenu.Item>
      {#if !sample.archived_at}
        <DropdownMenu.Separator />
        <DropdownMenu.Item
          variant="destructive"
          onclick={() => (directory.dialog = { kind: 'archive', sample: current })}
        >
          Archive sample…
        </DropdownMenu.Item>
      {/if}
    </DropdownMenu.Content>
  </DropdownMenu.Root>
{/if}
{#if !foldNew}
  <Button size="md" class="text-base" onclick={create}>
    <Plus aria-hidden="true" class="size-4" />New sample
  </Button>
{/if}
