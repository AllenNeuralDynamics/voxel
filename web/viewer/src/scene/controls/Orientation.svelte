<script lang="ts">
  import { Button } from '@voxel/kit';
  import { Check, Move3d } from '@voxel/kit/icons';

  import { orientationRows } from '../camera/orientations';
  import { getViewer } from '../context';
  import Group from './Group.svelte';
  import Panel from './Panel.svelte';

  const viewer = getViewer();
  const active = $derived(viewer.active);
  const choices = $derived(orientationRows(viewer.orientations));
  const current = $derived(choices.find(({ preset, alias }) => preset.id === active.id || alias?.id === active.id));
  const caption = $derived(current?.alias?.label ?? active.label);
</script>

{#if choices.length > 1}
  <Group label="Camera orientation">
    <Panel label="Orientation" icon={Move3d} text={caption} menu shortcut="V" align="end" width="19rem">
      <ul aria-label="Camera orientation" class="grid gap-0.5">
        {#each choices as row (row.preset.id)}
          {@const { preset, alias } = row}
          {@const selected = row === current}
          <li class:separate={row.separate} class="min-w-0">
            <Button
              variant="ghost"
              class="h-ui-md w-full min-w-0 justify-start gap-2 px-1.5 text-left font-normal *:min-w-0 *:grow aria-pressed:bg-accent-tint aria-pressed:text-accent-fg"
              aria-pressed={selected}
              aria-keyshortcuts={preset.shortcut}
              data-initial-focus={selected ? '' : undefined}
              onclick={() => {
                viewer.setOrientation(preset.id);
                viewer.controls.openPanel = undefined;
                viewer.focus();
              }}
            >
              <Check aria-hidden="true" class={selected ? 'size-3.5' : 'invisible size-3.5'} />
              <span class="mr-auto truncate"
                >{preset.label}{#if alias}<span class="text-fg-muted">{' (' + alias.label + ')'}</span>{/if}</span
              >
              {#if preset.shortcut}<kbd aria-hidden="true" class="w-5 shrink-0 text-center">{preset.shortcut}</kbd>{/if}
            </Button>
          </li>
        {/each}
      </ul>
    </Panel>
  </Group>
{/if}

<style>
  .separate {
    margin-top: 0.3rem;
    border-top: 1px solid var(--line-muted);
    padding-top: 0.4rem;
  }
  kbd {
    font: inherit;
    font-size: 0.86rem;
    color: var(--fg-muted);
  }
</style>
