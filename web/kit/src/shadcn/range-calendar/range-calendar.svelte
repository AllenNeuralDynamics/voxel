<script lang="ts">
  import { parseDate } from '@internationalized/date';
  import { RangeCalendar as Calendar } from 'bits-ui';

  import { buttonVariants } from '../../controls/Button.svelte';
  import { ChevronRight } from '../../icons';
  import { cn } from '../../utils/cn';

  /** A single month of local calendar days. Each bound uses YYYY-MM-DD or an empty string. */
  let {
    start = $bindable(''),
    end = $bindable(''),
    label = 'Date range',
    class: className
  }: {
    start?: string;
    end?: string;
    label?: string;
    class?: string;
  } = $props();

  function day(text: string) {
    if (!text) return;
    try {
      return parseDate(text);
    } catch {
      // A partially edited date or a malformed saved filter has no calendar day.
      return undefined;
    }
  }

  const value = $derived.by(() => {
    const from = day(start);
    const to = day(end);
    // Bits selects from a start day. Show an upper bound alone as a single highlighted day.
    return { start: from ?? to, end: from && to && from.compare(to) > 0 ? undefined : to };
  });

  const nav = buttonVariants({ size: 'icon-sm', variant: 'quiet' });
  const select =
    'h-ui-sm cursor-pointer rounded-sm bg-transparent px-1 font-medium hover:bg-element-hover focus-visible:outline-focus';
</script>

<Calendar.Root
  {value}
  onValueChange={(range) => {
    start = range.start?.toString() ?? '';
    end = range.end?.toString() ?? '';
  }}
  calendarLabel={label}
  weekdayFormat="short"
  fixedWeeks
  preventDeselect
  disableDaysOutsideMonth={false}
  class={cn('relative text-base tabular-nums select-none', className)}
>
  {#snippet children({ months, weekdays })}
    <Calendar.Header class="mb-1 flex items-center justify-between gap-1">
      <Calendar.PrevButton type="button" class={nav}>
        <ChevronRight class="size-4 rotate-180" aria-hidden="true" />
      </Calendar.PrevButton>
      <div class="flex items-center gap-1">
        <Calendar.MonthSelect class={select} />
        <Calendar.YearSelect class={select} />
      </div>
      <Calendar.NextButton type="button" class={nav}>
        <ChevronRight class="size-4" aria-hidden="true" />
      </Calendar.NextButton>
    </Calendar.Header>
    {#each months as month (month)}
      <Calendar.Grid class="w-full table-fixed border-separate border-spacing-x-0 border-spacing-y-0.5">
        <Calendar.GridHead>
          <Calendar.GridRow>
            {#each weekdays as weekday, i (i)}
              <Calendar.HeadCell scope="col" class="h-ui-xs text-center text-sm font-normal text-fg-muted">
                {weekday.slice(0, 2)}
              </Calendar.HeadCell>
            {/each}
          </Calendar.GridRow>
        </Calendar.GridHead>
        <Calendar.GridBody>
          {#each month.weeks as weekDates (weekDates)}
            <Calendar.GridRow>
              {#each weekDates as date (date)}
                <Calendar.Cell
                  {date}
                  month={month.value}
                  class="p-0 first:rounded-s-sm last:rounded-e-sm data-highlighted:bg-accent-tint data-range-end:rounded-e-sm data-range-start:rounded-s-sm data-selected:bg-accent-tint"
                >
                  <Calendar.Day
                    class={cn(
                      'grid h-ui-md cursor-pointer place-items-center rounded-sm focus-visible:relative focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus',
                      'not-data-selected:hover:bg-element-hover not-data-selected:data-outside-month:text-fg-muted not-data-selected:data-today:font-semibold not-data-selected:data-today:text-accent-fg',
                      'data-range-end:bg-accent data-range-end:text-on-accent data-range-start:bg-accent data-range-start:text-on-accent'
                    )}
                  />
                </Calendar.Cell>
              {/each}
            </Calendar.GridRow>
          {/each}
        </Calendar.GridBody>
      </Calendar.Grid>
    {/each}
  {/snippet}
</Calendar.Root>
