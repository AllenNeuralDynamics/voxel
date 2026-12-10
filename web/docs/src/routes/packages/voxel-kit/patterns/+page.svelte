<script lang="ts">
  import { resolve } from '$app/paths';
  import DocsHeader from '$lib/DocsHeader.svelte';
  import { Button, NumberInput, RadioBar, Slider, TextBox } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { ArrowRight, Check, CircleAlert, DotsSpinner, Plus, Square, TriangleAlert } from '@voxel/kit/icons';

  import { styles } from '../guide-styles';

  const here = resolve('/packages/voxel-kit/patterns');

  const STATUS = {
    running: { label: 'Running', icon: DotsSpinner, color: 'text-fg-muted' },
    done: { label: 'Done', icon: Check, color: 'text-fg-muted' },
    stopped: { label: 'Stopped', icon: Square, color: 'text-fg-muted' },
    failed: { label: 'Failed', icon: CircleAlert, color: 'text-danger-fg' },
    interrupted: { label: 'Interrupted', icon: TriangleAlert, color: 'text-warning-fg' }
  };
  type Run = { id: string; instrument: string; time: string; done: number; total: number; status: keyof typeof STATUS };
  const DAYS: { label: string; runs: Run[] }[] = [
    {
      label: 'Today',
      runs: [
        { id: 'brain-07', instrument: 'Bench 1', time: '10:42 – 13:25', done: 18, total: 42, status: 'running' },
        { id: 'kidney-02', instrument: 'Bench 4', time: '09:41 – 09:58', done: 2, total: 10, status: 'failed' },
        { id: 'brain-06b', instrument: 'Bench 1', time: '07:15 – 08:10', done: 12, total: 12, status: 'done' }
      ]
    },
    {
      label: 'Yesterday',
      runs: [
        { id: 'brain-06', instrument: 'Bench 3', time: '16:20 – 19:05', done: 24, total: 24, status: 'done' },
        { id: 'test-1020', instrument: 'Bench 1', time: '15:30 – 15:52', done: 3, total: 8, status: 'stopped' },
        { id: 'heart-00', instrument: 'Bench 2', time: '14:00 – 14:48', done: 4, total: 9, status: 'interrupted' }
      ]
    }
  ];
  const FACTS = [
    ['Instrument', 'Bench 1'],
    ['Instrument', 'ExaSPIM'],
    ['Operator', 'jlee'],
    ['Volumes', '18 of 42'],
    ['Started', 'Today, 10:42'],
    ['Ends about', '13:25']
  ];
  const FILTERS = ['BP525', 'BP600', 'BP700'];
  const LOGS = [
    { time: '10:42:03', level: 'info', text: 'Acquisition brain-07 started' },
    { time: '10:42:05', level: 'info', text: 'camera_1 streaming at 6.0 fps' },
    { time: '10:58:11', level: 'warning', text: 'fw_emission did not reach BP525 in 2 s' },
    { time: '11:02:40', level: 'info', text: 'Tile 18 of 42 done' }
  ];

  let selectedRun = $state('brain-07');
  let grouping = $state('type');
  let source = $state(12);
  let output = $state(69.6);
  let exposure = $state(9.35);
  let filter = $state('BP600');
  let search = $state('');
</script>

<DocsHeader title="Patterns" />

<div class={styles.body}>
  <section class={styles.section}>
    <h2 class={styles.heading}>Table</h2>
    <div class="frame-raised px-2 pt-1 pb-2">
      <table class="w-full border-separate border-spacing-0 text-left text-base">
        <thead>
          <tr>
            {#each ['Run', 'Instrument', 'Time', 'Volumes', 'Status'] as heading (heading)}
              <th scope="col" class="h-8 border-b border-line-faint px-2.5 text-sm font-normal text-fg-muted">
                {heading}
              </th>
            {/each}
            <th scope="col" class="w-px border-b border-line-faint"><span class="sr-only">Open</span></th>
          </tr>
        </thead>
        {#each DAYS as day (day.label)}
          <tbody>
            <tr>
              <th colspan="6" scope="colgroup" class="px-2.5 pt-4 pb-1 text-sm font-medium text-fg-muted"
                >{day.label}</th
              >
            </tr>
            {#each day.runs as run, index (run.id)}
              {@const status = STATUS[run.status]}
              {@const Icon = status.icon}
              {@const selected = run.id === selectedRun}
              {@const cell = cn(
                'h-10 px-2.5 whitespace-nowrap transition-colors first:rounded-l-md last:rounded-r-md group-hover:bg-tint',
                index > 0 && 'border-t border-line-faint',
                'group-hover:border-transparent [tr:hover+tr>&]:border-transparent',
                selected &&
                  'border-transparent bg-element-selected group-hover:bg-element-selected [tr.selected+tr>&]:border-transparent'
              )}
              <tr class={cn('group cursor-pointer', selected && 'selected')} onclick={() => (selectedRun = run.id)}>
                <td class={cell}><span class="font-mono text-fg">{run.id}</span></td>
                <td class={cell}>{run.instrument}</td>
                <td class="{cell} tabular-nums">{run.time}</td>
                <td class="{cell} tabular-nums">
                  {#if run.status === 'running'}
                    <span class="inline-flex items-center gap-2">
                      <span class="block h-1.5 w-12 overflow-hidden rounded-full bg-track">
                        <span
                          class="block h-full rounded-full bg-success-muted"
                          style:width="{(run.done / run.total) * 100}%"
                        ></span>
                      </span>
                      {run.done} of {run.total}
                    </span>
                  {:else}
                    {run.done} of {run.total}
                  {/if}
                </td>
                <td class={cell}>
                  <span class="inline-flex items-center gap-1.5 {status.color}">
                    <Icon class="size-3.5" aria-hidden="true" />{status.label}
                  </span>
                </td>
                <td class="{cell} text-fg-muted"><ArrowRight class="size-3.5" aria-hidden="true" /></td>
              </tr>
            {/each}
          </tbody>
        {/each}
      </table>
    </div>
  </section>

  <div class="grid grid-cols-2 gap-x-6 gap-y-12">
    <section class={styles.section}>
      <h2 class={styles.heading}>Facts</h2>
      <dl class="grid grid-cols-3 gap-x-4 gap-y-3 frame-raised px-4 py-3.5">
        {#each FACTS as [term, value] (term)}
          <div class="flex min-w-0 flex-col">
            <dt class="text-sm text-fg-muted">{term}</dt>
            <dd class="text-base text-fg tabular-nums">{value}</dd>
          </div>
        {/each}
      </dl>
    </section>

    <section class={styles.section}>
      <h2 class={styles.heading}>Empty</h2>
      <div class="flex flex-col items-center gap-1 frame-raised px-4 py-7 text-center">
        <span class="text-base font-medium text-fg">No presets yet</span>
        <span class="text-base text-fg-muted">Save the settings of a run as a preset.</span>
        <Button variant="secondary" class="mt-3"><Plus class="size-3.5" />Save as preset</Button>
      </div>
    </section>

    <section class={styles.section}>
      <h2 class={styles.heading}>Bar and framed list</h2>
      <div class="flex h-[15.5rem] flex-col overflow-hidden frame-bordered bg-pane">
        <div class="bottom-panel-bar">
          <TextBox
            live
            size="sm"
            value={search}
            onChange={(text) => (search = text)}
            placeholder="Search logs"
            aria-label="Search logs"
            class="w-48"
          />
          <span class="ml-auto text-sm text-fg-muted tabular-nums">4 lines</span>
        </div>
        <div class="bottom-panel-box py-1.5 font-mono">
          {#each LOGS.filter((line) => line.text.toLowerCase().includes(search.toLowerCase())) as line (line.time)}
            <div class="flex gap-3 px-3 py-0.5">
              <span class="text-fg-faint tabular-nums">{line.time}</span>
              <span class={line.level === 'warning' ? 'text-warning-fg' : 'text-fg'}>{line.text}</span>
            </div>
          {/each}
        </div>
      </div>
    </section>
  </div>
</div>
