<script lang="ts">
  import ArrowRight from '~icons/lucide/arrow-right';

  export interface LinkRow {
    label: string;
    href: string;
    /** A short fact after the label, such as "Online". */
    note?: string;
    /** The note is a problem, such as "Offline". */
    alert?: boolean;
    /** Load the page again from the server, such as to try again after an error. */
    reload?: boolean;
  }

  let { rows }: { rows: LinkRow[] } = $props();
</script>

<ul class="w-full divide-y divide-line border-y border-line">
  {#each rows as row (row.href)}
    <li>
      <a
        class="group flex items-center gap-3 py-3 text-lg hover:bg-element-hover focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus"
        href={row.href}
        data-sveltekit-reload={row.reload ? '' : undefined}
      >
        <span class="min-w-0 flex-1 truncate">{row.label}</span>
        {#if row.note}
          <span class={['text-base', row.alert ? 'text-danger-fg' : 'text-fg-muted']}>{row.note}</span>
        {/if}
        <span class="flex items-center gap-1 text-base text-fg-faint group-hover:text-fg-muted">
          {row.reload ? 'Reload' : 'Open'}
          <ArrowRight class="size-4" aria-hidden="true" />
        </span>
      </a>
    </li>
  {/each}
</ul>
