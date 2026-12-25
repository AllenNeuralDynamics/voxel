<script lang="ts">
  import { Hand, Orbit } from '@voxel/kit/icons';

  import { toggleTool, toolKeys } from '../camera/navigation';
  import { getViewer } from '../context';
  import Action from './Action.svelte';
  import Group from './Group.svelte';

  const viewer = getViewer();
  const tools = {
    pan: { label: 'Pan', icon: Hand },
    orbit: { label: 'Orbit', icon: Orbit }
  };
</script>

{#if viewer.tools.length > 1}
  <Group label="Drag mode">
    {#each viewer.tools.filter((tool) => tool !== 'none') as tool (tool)}
      <Action
        {...tools[tool]}
        shortcut={toolKeys[tool]}
        active={viewer.tool === tool}
        onclick={() => {
          toggleTool(viewer, tool);
          viewer.controls.openPanel = undefined;
          viewer.focus();
        }}
      />
    {/each}
  </Group>
{/if}
