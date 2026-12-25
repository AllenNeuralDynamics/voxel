<script lang="ts">
  import type { Snippet } from 'svelte';

  import { goto } from '$app/navigation';
  import type { OutlineKind } from '$lib/models/instrument/plan';
  import { OUTLINE_LABELS } from '$lib/ui/acquisition';
  import { useAppBar } from '$lib/ui/shell/app-bar/app-bar.svelte';
  import { Button, buttonVariants, Dialog, DropdownMenu } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { Plus, Trash } from '@voxel/kit/icons';
  import { SplitView } from '@voxel/kit/pane';

  import type { LayoutProps } from './$types';
  import { PlanPage, providePlan } from './plan.svelte';
  import PlanScene from './PlanScene.svelte';

  let { children }: LayoutProps = $props();

  const plan = providePlan(new PlanPage());
  const { session, taskId } = $derived(plan);
  const stageAt = $derived(session?.stage.completePosition);
  const canAdd = $derived(!plan.readOnly && !!plan.instrument && stageAt !== undefined);

  let controls = $state<Snippet>();
  let confirming = $state(false);

  useAppBar(() => ({
    crumbs:
      taskId === undefined
        ? [{ label: 'Run' }]
        : [
            { label: 'Run', href: plan.href },
            { label: taskId, items: plan.tasks.map((task) => ({ label: task.id, href: plan.taskHref(task.id) })) }
          ],
    actions: [
      ...(taskId === undefined
        ? []
        : [
            {
              label: 'Delete',
              icon: Trash,
              danger: true,
              disabled: plan.readOnly,
              onclick: () => (confirming = true)
            }
          ]),
      { bar: addBar, menu: addItems },
      ...(controls ? [{ bar: controls }] : [])
    ]
  }));

  async function add(kind: OutlineKind): Promise<void> {
    const task = stageAt && session?.draftTask(kind, stageAt);
    if (!session || !task) return;
    await session.addTask(task);
    await goto(plan.taskHref(task.id));
  }

  async function remove(): Promise<void> {
    confirming = false;
    if (!session || taskId === undefined) return;
    await session.removeTasks([taskId]);
    await goto(plan.href);
  }
</script>

{#snippet addBar()}
  <DropdownMenu.Root>
    <DropdownMenu.Trigger
      class={buttonVariants({ variant: 'secondary', size: 'md', class: 'text-base' })}
      disabled={!canAdd}
    >
      <Plus class="size-4" aria-hidden="true" />Add task
    </DropdownMenu.Trigger>
    <DropdownMenu.Content align="end" sideOffset={6} class="min-w-48">
      {@render addItems()}
    </DropdownMenu.Content>
  </DropdownMenu.Root>
{/snippet}

{#snippet addItems()}
  <DropdownMenu.Label>At the stage position</DropdownMenu.Label>
  {#each Object.entries(OUTLINE_LABELS) as [kind, label] (kind)}
    <DropdownMenu.Item
      disabled={!canAdd || !stageAt || !session?.draftTask(kind as OutlineKind, stageAt)}
      onclick={() => reportFailure(add(kind as OutlineKind))}
    >
      {label}
    </DropdownMenu.Item>
  {/each}
{/snippet}

<Dialog.Root bind:open={confirming}>
  <Dialog.Content size="sm" showCloseButton={false}>
    <Dialog.Header>
      <Dialog.Title>Delete task “{taskId}”</Dialog.Title>
    </Dialog.Header>
    <Dialog.Footer>
      <Button variant="secondary" onclick={() => (confirming = false)}>Cancel</Button>
      <Button variant="danger" onclick={() => reportFailure(remove())}>Delete</Button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>

<SplitView
  persist="plan"
  main="stage"
  panes={{
    page: { horizontal: { min: 26, default: 32, max: 48 }, vertical: { min: 28, default: 28 } },
    stage: { horizontal: { min: 32 }, vertical: { min: 10 } }
  }}
  bind:controls
>
  {#snippet page()}
    {@render children()}
  {/snippet}
  {#snippet stage()}
    <div class="h-full min-h-0 min-w-0 overflow-hidden">
      <PlanScene />
    </div>
  {/snippet}
</SplitView>
