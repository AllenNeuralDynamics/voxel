<script lang="ts">
  import type { Snippet } from 'svelte';
  import type { ClassValue } from 'svelte/elements';
  import { SvelteSet } from 'svelte/reactivity';

  import type { LogEntry, LogPage } from '$lib/api/generated';
  import { Prefs } from '$lib/ui/prefs';
  import { time } from '$lib/ui/time';
  import { Button, buttonVariants, DropdownMenu, Select, TextBox, toast } from '@voxel/kit';
  import { describeChain, reportFailure } from '@voxel/kit/failures';
  import { ChevronsDownUp, ChevronsUpDown, Download, WrapText } from '@voxel/kit/icons';

  interface Props {
    /** The lines it has. */
    lines: LogEntry[];
    /** Load the next page when exporting the whole log. */
    loadPage: (after: number) => Promise<LogPage>;
    /** Names the exported file, with no extension. */
    fileName: string;
    /** What the list says when it has no lines. */
    emptyText?: string;
    /** More buttons, at the right end of the header. */
    actions?: Snippet;
    class?: ClassValue;
  }

  /**
   * A log: a header with the filters at the left and the view and export at the right, then the lines that pass the
   * filters, oldest first. It has no background or frame of its own; the container gives them. In a container of a
   * set height, the lines scroll under the header and start at the newest; else they grow with the page.
   */
  let { lines, loadPage, fileName, emptyText = 'No log lines', actions, class: className }: Props = $props();

  // A level shows its lines and those of every level above it, as a Python logger's level does. The lowest level is
  // kept for the browser; the search and the source are for this view.
  const LEVEL_NAMES = { 10: 'Debug', 20: 'Info', 30: 'Warning', 40: 'Error' } as const;
  let words = $state('');
  let source = $state('');
  const sources = $derived([...new Set(lines.map((line) => line.logger))].sort());
  const shown = $derived.by(() => {
    const lowest = Prefs.logLevel.get();
    const found = words.trim().toLowerCase();
    return lines.filter(
      (line) =>
        line.level >= lowest &&
        (!source || line.logger === source) &&
        (!found || line.message.toLowerCase().includes(found) || line.logger.toLowerCase().includes(found))
    );
  });
  const wrap = $derived(Prefs.logWrap.get());
  // The lines whose error is open. Expand all opens those shown; once all are open, the button collapses them.
  const opened = new SvelteSet<number>();
  const withErrors = $derived(shown.filter((line) => line.cause.length > 0));
  const allOpen = $derived(withErrors.length > 0 && withErrors.every((line) => opened.has(line.seq)));
  const TOGGLE = buttonVariants({ variant: 'toggle', size: 'icon-sm' });

  function logTone(level: number) {
    if (level >= 40) return 'text-danger-fg';
    if (level >= 30) return 'text-warning-fg';
    return level >= 20 ? 'text-fg' : 'text-fg-faint';
  }

  const LEVELS: Record<number, string> = { 10: 'DEBUG', 20: 'INFO', 30: 'WARNING', 40: 'ERROR', 50: 'CRITICAL' };
  const indent = (text: string): string => text.replace(/^/gm, '    ');

  /** 1 line of text for each entry, as a Python log reads; the error and its traceback follow it, indented. */
  function asText(entries: LogEntry[]): string {
    return entries
      .map((line) =>
        [
          `${line.emitted_at} ${LEVELS[line.level] ?? `LEVEL ${line.level}`} ${line.logger}: ${line.message}`,
          ...(line.cause.length > 0 ? [indent(describeChain(line.cause))] : []),
          ...(line.detail ? [indent(line.detail.trimEnd())] : [])
        ].join('\n')
      )
      .join('\n')
      .concat('\n');
  }

  async function download(format: 'log' | 'jsonl'): Promise<void> {
    const read = loadPage;
    const name = fileName;
    const all: LogEntry[] = [];
    for (let after: number | null = 0; after !== null;) {
      const found: LogPage = await read(after);
      all.push(...found.items);
      after = found.next_after_seq;
    }
    const text = format === 'log' ? asText(all) : all.map((line) => `${JSON.stringify(line)}\n`).join('');
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
    link.download = `${name}.${format}`;
    link.click();
    URL.revokeObjectURL(link.href);
  }

  async function copyShown(): Promise<void> {
    await navigator.clipboard.writeText(asText(shown));
    toast(`Copied ${shown.length} ${shown.length === 1 ? 'line' : 'lines'}`);
  }
</script>

{#snippet logLine(line: LogEntry)}
  {@const tone = logTone(line.level)}
  <li
    class={[
      'grid grid-cols-[5rem_minmax(0,1fr)_auto] gap-x-3 px-3 hover:bg-tint @max-[31rem]/log:grid-cols-[5rem_minmax(0,1fr)] @max-[31rem]/log:py-1',
      wrap && 'items-start'
    ]}
  >
    <time class="text-fg-faint" datetime={line.emitted_at}>{time(new Date(line.emitted_at))}</time>
    <span
      class={['@max-[31rem]/log:col-span-full', wrap ? 'wrap-break-word whitespace-pre-wrap' : 'truncate', tone]}
      title={wrap ? undefined : line.message}>{line.message}</span
    >
    <span
      class="max-w-48 truncate text-fg-faint @max-[31rem]/log:col-start-2 @max-[31rem]/log:row-start-1 @max-[31rem]/log:max-w-none @max-[31rem]/log:text-right"
      title={line.logger}>{line.logger}</span
    >
    {#if line.cause.length > 0}
      <details
        class="col-span-2 col-start-2 pb-1 @max-[31rem]/log:col-start-1"
        bind:open={() => opened.has(line.seq), (open) => (open ? opened.add(line.seq) : opened.delete(line.seq))}
      >
        <summary class={['cursor-pointer', tone]}>{describeChain(line.cause)}</summary>
        {#if line.detail}<pre class="overflow-x-auto text-fg-muted">{line.detail}</pre>{/if}
      </details>
    {/if}
  </li>
{/snippet}

<section class={['flex min-h-0 flex-col text-sm', className]} aria-label="Log">
  <!-- A kit section header's height and side padding; the boxes wrap on a narrow page. The search box comes first, as
       it is used most. The source box grows to fit the picked name, up to a limit. -->
  <div class="flex min-h-10 shrink-0 flex-wrap items-center gap-1 border-b border-line-faint px-2.5 py-1">
    <TextBox
      size="sm"
      class="min-w-24 flex-[0_1_13rem] @max-[31rem]/log:grow"
      live
      placeholder="Search"
      aria-label="Search the log"
      value={words}
      onChange={(text) => (words = text)}
    />
    <Select
      size="sm"
      class="w-auto max-w-[18rem] min-w-[min(10rem,100%)] flex-[0_1_auto] @max-[31rem]/log:grow"
      aria-label="Source"
      value={source}
      options={['', ...sources]}
      formatLabel={(name) => name || 'All sources'}
      onChange={(name) => (source = name)}
    />
    <Select
      size="sm"
      class="flex-[0_0_7rem]"
      aria-label="Lowest level"
      title="Shows this level and above"
      value={Prefs.logLevel.get()}
      options={[10, 20, 30, 40] as const}
      formatLabel={(level) => LEVEL_NAMES[level]}
      onChange={Prefs.logLevel.set}
    />
    <!-- The view and export buttons stay together when the header wraps. -->
    <div class="ml-auto flex gap-1">
      <span class="segmented">
        <button
          type="button"
          class={TOGGLE}
          aria-pressed={wrap}
          title="Wrap long lines: {wrap ? 'on' : 'off'}"
          aria-label="Wrap long lines"
          onclick={() => Prefs.logWrap.set(!wrap)}><WrapText class="size-4" /></button
        >
      </span>
      <Button
        variant="secondary"
        size="icon-sm"
        disabled={withErrors.length === 0}
        title={allOpen ? 'Collapse all errors' : 'Expand all errors'}
        aria-label={allOpen ? 'Collapse all errors' : 'Expand all errors'}
        onclick={() => (allOpen ? opened.clear() : withErrors.forEach((line) => opened.add(line.seq)))}
      >
        {#if allOpen}<ChevronsDownUp class="size-4" />{:else}<ChevronsUpDown class="size-4" />{/if}
      </Button>
      <DropdownMenu.Root>
        <DropdownMenu.Trigger
          class={buttonVariants({
            variant: 'secondary',
            size: 'icon-sm',
            class: 'data-[state=open]:bg-element-active'
          })}
          title="Export log"
          aria-label="Export log"
        >
          <Download class="size-4" />
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="end">
          <DropdownMenu.Item onSelect={() => reportFailure(download('log'))}>Download as text</DropdownMenu.Item>
          <DropdownMenu.Item onSelect={() => reportFailure(download('jsonl'))}>Download as JSONL</DropdownMenu.Item>
          <DropdownMenu.Separator />
          <DropdownMenu.Item disabled={shown.length === 0} onSelect={() => reportFailure(copyShown())}
            >Copy shown lines</DropdownMenu.Item
          >
        </DropdownMenu.Content>
      </DropdownMenu.Root>
      {@render actions?.()}
    </div>
  </div>
  <!-- Reversed, so a list that scrolls starts at its end and keeps the newest line in view. -->
  <ol class="flex min-h-0 flex-1 flex-col-reverse overflow-y-auto py-2 font-mono">
    {#each shown.toReversed() as line (line.seq)}
      {@render logLine(line)}
    {:else}
      <li class="px-3 font-sans text-fg-muted">{lines.length ? 'No lines match' : emptyText}</li>
    {/each}
  </ol>
</section>
