import type { RowData } from '@tanstack/svelte-table';
import { tick } from 'svelte';

import { afterNavigate, goto } from '$app/navigation';
import type { Grid } from '$lib/ui/data-table/table';
import { useShortcut } from '$lib/ui/shortcuts';
import type { Pref } from '@voxel/kit/pref';

export interface Directory {
  readonly wide: boolean;
  readonly visible: boolean;
  readonly selected: string;
  readonly result: { isPending: boolean; isSuccess: boolean };
  readonly pageSize: Pref<number>;
  readonly pageNumber: number;
  readonly hasNext: boolean;
  readonly hasPrevious: boolean;
  prefetchNext(): void;
  firstPage(): void;
  nextPage(): void;
  previousPage(): void;
}

type NavigationOptions<T extends RowData> = {
  element: () => HTMLElement;
  href: (id: string) => string;
} & (
  | { table: Grid<T>; compact: () => boolean; list: Directory & { expand(): void; back(): void } }
  | {
      items: () => readonly { id: string }[];
      list: Directory & { overlay: boolean; show(): void; hide(): void };
      activate: () => void;
    }
);

/** Keep keyboard focus and row selection across pagination, pane changes and record navigation. */
export function useListNavigation<T extends RowData>(options: NavigationOptions<T>) {
  const { list, element, href } = options;
  const { wide, visible, selected: picked } = $derived(list);
  const compact = $derived(!('table' in options) || options.compact());
  const results = $derived('table' in options ? options.table.getRowModel().rows : options.items());

  function indexOf(key: string) {
    if ('table' in options) return options.table.getRowModel().rowsById[key]?.getDisplayIndex() ?? -1;
    return results.findIndex((item) => item.id === key);
  }

  // Only the URL selects a record. Remember where to return focus when the list reappears.
  let tabStop = $state('');
  const focusKey = $derived(indexOf(picked || tabStop) >= 0 ? picked || tabStop : (results[0]?.id ?? ''));
  function rowElement(key: string) {
    return element()?.querySelector<HTMLElement>('[data-list-row="' + CSS.escape(key) + '"]');
  }
  // Replacing the renderer or returning from a full page can remove the focused row.
  const presentation = $derived(!visible ? (wide ? 'expanded' : 'narrow') : compact ? 'compact' : 'table');
  let previous: typeof presentation | undefined;
  $effect.pre(() => {
    const returning = previous === 'expanded' || (previous === 'narrow' && (!picked || 'items' in options));
    previous = presentation;
    const key = focusKey;
    if (!visible || document.activeElement === element()) return;
    const restore =
      returning ||
      (element()?.contains(document.activeElement) && document.activeElement?.closest('[data-list-row],thead'));
    void tick().then(() => {
      if (restore) focusRow(key);
      else rowElement(key)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    });
  });
  function focusRow(key: string) {
    const row = rowElement(key);
    if (!row) {
      if (compact) focusSearch();
      else element()?.querySelector<HTMLButtonElement>('thead button')?.focus();
      return;
    }
    tabStop = key;
    row.focus({ preventScroll: true });
    row.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }
  function focusSearch() {
    element().querySelector<HTMLInputElement>('input[data-filter-search]')?.focus();
  }
  function focusTable() {
    focusRow(focusKey);
  }
  afterNavigate(() => {
    if (picked) tabStop = picked;
  });

  $effect(() => {
    if (wide && !picked && list.result.isSuccess && focusKey) void openRecord(focusKey);
  });

  async function openRecord(key: string, activate = false) {
    if (picked !== key) {
      await goto(href(key), { keepFocus: wide, noScroll: true, replaceState: wide });
    }
    if (picked !== key) return;
    if ('items' in options) {
      if (activate || !wide) options.activate();
    } else if (wide && activate) options.list.expand();
  }

  // A shortcut can move focus into an input before keyup. Ignore repeats at keydown.
  const shortcutOptions = { preventDefault: false, stopPropagation: false, requireReset: false };
  function shortcut(event: KeyboardEvent, action: () => void) {
    if (event.defaultPrevented || event.repeat || event.isComposing || !(event.target instanceof HTMLElement)) return;
    if (event.target.closest('[role=dialog],[role=menu],[role=listbox]')) return;
    event.preventDefault();
    action();
  }
  function showFilters() {
    element().querySelector<HTMLButtonElement>('button[data-filters]')?.click();
  }
  function inList(event: KeyboardEvent, action: () => void) {
    if (visible) shortcut(event, action);
    else if ('items' in options)
      shortcut(event, () => {
        options.list.show();
        void tick().then(action);
      });
  }
  function back(event: KeyboardEvent) {
    if ('items' in options && options.list.overlay) shortcut(event, options.list.hide);
    else if (!visible) shortcut(event, 'table' in options ? options.list.back : options.list.show);
    else if (event.target instanceof Node && !element().contains(event.target))
      shortcut(event, focusKey ? focusTable : focusSearch);
  }
  useShortcut('searchList', (event) => inList(event, focusSearch), shortcutOptions);
  useShortcut('filterList', (event) => inList(event, showFilters), shortcutOptions);
  useShortcut('backToList', back, shortcutOptions);

  function selectRow(key: string) {
    focusRow(key);
    if (wide) void openRecord(key);
  }

  // Hold focus on the pane while loading. A slow response must not steal it back.
  let landing = $state<0 | -1>();
  $effect(() => {
    if (landing === undefined || list.result.isPending) return;
    const next = results.at(landing);
    landing = undefined;
    if (!visible || document.activeElement !== element()) return;
    if (next) selectRow(next.id);
    else element().querySelector<HTMLButtonElement>('footer button:not(:disabled)')?.focus();
  });

  function move(at: number, to: number) {
    const next = results[to];
    if (next) {
      const threshold = results.length - 5;
      if (at < threshold && to >= threshold) list.prefetchNext();
      selectRow(next.id);
      return;
    }
    const forward = to >= results.length;
    if (forward ? !list.hasNext : !list.hasPrevious) return;
    element().focus({ preventScroll: true });
    landing = forward ? 0 : -1;
    if (forward) list.nextPage();
    else list.previousPage();
  }

  function listKey(event: KeyboardEvent) {
    if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey || !visible)
      return;
    const target = event.target;
    if (!(target instanceof HTMLElement) || (event.shiftKey && event.key !== 'Tab')) return;
    if (target.closest('thead') && event.key === 'ArrowDown' && focusKey) {
      event.preventDefault();
      focusTable();
      return;
    }
    const key = target.dataset.listRow;
    if (!key) return;
    const at = indexOf(key);
    if (at < 0) return;
    const header =
      !compact &&
      ((event.key === 'ArrowUp' && at === 0 && !list.hasPrevious && !event.repeat) ||
        (event.shiftKey && event.key === 'Tab'));
    if (header) element().querySelector<HTMLButtonElement>('thead button')?.focus();
    else if (event.key === 'ArrowUp') move(at, at - 1);
    else if (event.key === 'ArrowDown') move(at, at + 1);
    else if (event.key === 'Home') move(at, 0);
    else if (event.key === 'End') move(at, results.length - 1);
    else if (event.key === 'Enter') void openRecord(key, true);
    else return;
    event.preventDefault();
  }

  function rowEvents(key: string) {
    return {
      'data-list-row': key,
      tabindex: key === focusKey ? 0 : -1,
      onclick: (event: MouseEvent) => {
        if (event.button !== 0 || event.detail > 1 || event.metaKey || event.ctrlKey || event.altKey || event.shiftKey)
          return;
        focusRow(key);
        void openRecord(key);
      },
      ondblclick: () => {
        if (wide) void openRecord(key, true);
      }
    };
  }

  return { focusTable, focusSearch, listKey, rowEvents };
}
