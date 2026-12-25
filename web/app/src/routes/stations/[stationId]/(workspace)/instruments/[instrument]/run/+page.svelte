<script lang="ts">
  import type { SpimTask } from '$lib/models/instrument/plan';
  import LevelIcon from '$lib/ui/diagnostics/LevelIcon.svelte';
  import { Section } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { reportFailure } from '@voxel/kit/failures';
  import * as Sortable from '@voxel/kit/sortable';

  import { usePlan } from './plan.svelte';
  import Positions from './Positions.svelte';
  import RunCard from './RunCard.svelte';

  const plan = usePlan();
  const { tasks, session } = $derived(plan);
  const { focus } = plan;

  /** Planned tasks give their volume count; a task with no plan gives its reason. */
  function summary(task: SpimTask): { volumes: number } | { problem: string } | undefined {
    const planned = session?.planned(task.id);
    if (!planned) return undefined;
    if ('code' in planned) return { problem: planned.msg };
    if (planned.stops.length === 0) return { problem: 'Has no tiles' };
    return { volumes: planned.stops.length * task.profiles.length };
  }

  function reorder(reordered: SpimTask[]): void {
    reportFailure(session?.reorderTasks(reordered.map((task) => task.id)));
  }

  function plural(count: number, word: string): string {
    return `${count} ${word}${count === 1 ? '' : 's'}`;
  }
</script>

{#snippet count(planned: ReturnType<typeof summary>)}
  {#if planned === undefined}
    <span class="shrink-0 text-sm text-fg-muted">…</span>
  {:else if 'problem' in planned}
    <span class="shrink-0 text-sm text-danger-fg">No plan</span>
  {:else}
    <span class="shrink-0 text-sm text-fg-muted tabular-nums">{plural(planned.volumes, 'volume')}</span>
  {/if}
{/snippet}

<div class="@container/plan relative h-full min-h-0">
  <h1 class="sr-only">Run</h1>
  <div class="flex h-full min-h-0 flex-col @[54rem]/plan:flex-row">
    <div class="flex min-h-0 min-w-0 flex-1 flex-col gap-4 overflow-y-auto px-inset pt-2.5 pb-5">
      <Section heading="Tasks">
        {#if tasks.length > 0}
          <Sortable.Root
            items={tasks}
            key={(task) => task.id}
            onReorder={reorder}
            layout="vertical"
            class="flex flex-col gap-2.5 p-2"
            containerClass="-m-2"
            scroll={false}
          >
            {#snippet item(task: SpimTask)}
              {@const planned = summary(task)}
              {@const alerts = plan.alertsFor(tasks.findIndex((found) => found.id === task.id))}
              <Sortable.Item
                item={task}
                class={cn(
                  'flex min-w-0 items-stretch frame-raised-link',
                  focus.task === task.id && 'bg-floating ring-1 ring-control-line-hover'
                )}
              >
                <Sortable.Handle
                  item={task}
                  disabled={plan.readOnly}
                  class="mr-2 w-3 shrink-0 cursor-grab touch-none rounded-l-lg grip-dots text-line-faint hover:bg-tint hover:text-fg-faint active:cursor-grabbing"
                >
                  <span class="sr-only">Move {task.id}</span>
                </Sortable.Handle>
                <a
                  href={plan.taskHref(task.id)}
                  {@attach focus.taskLink(task.id)}
                  class="flex min-w-0 flex-1 flex-col gap-0.5 py-2 pr-3"
                >
                  <span class="flex min-w-0 items-baseline gap-2.5">
                    <span class="min-w-0 flex-1 truncate">{task.id}</span>
                    {@render count(planned)}
                  </span>
                  <span class="truncate text-sm text-fg-muted">{task.profiles.join(', ')}</span>
                  {#if alerts[0] && !session?.acquisition}
                    <span
                      class={[
                        'mt-0.5 flex min-w-0 items-start gap-1.5 text-sm',
                        alerts[0].level === 'warning' ? 'text-warning-fg' : 'text-danger-fg'
                      ]}
                    >
                      <LevelIcon level={alerts[0].level} />
                      <span class="min-w-0 flex-1 truncate" title={alerts[0].msg}>{alerts[0].msg}</span>
                      {#if alerts.length > 1}
                        <span class="shrink-0 text-fg-muted">{alerts.length - 1} more</span>
                      {/if}
                    </span>
                  {/if}
                </a>
              </Sortable.Item>
            {/snippet}
          </Sortable.Root>
        {:else}
          <p class="text-sm text-fg-muted">No tasks</p>
        {/if}
      </Section>
      <Positions />
    </div>
    <div
      inert={!session}
      class="max-h-[75%] shrink-0 overflow-y-auto border-t border-line-faint px-inset pt-2.5 pb-3 @[54rem]/plan:max-h-none @[54rem]/plan:w-md @[54rem]/plan:border-t-0 @[54rem]/plan:border-l"
    >
      <RunCard />
    </div>
  </div>
</div>
