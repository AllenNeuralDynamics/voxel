<script lang="ts">
  import { resolve } from '$app/paths';
  import { page } from '$app/state';
  import DocsHeader from '$lib/DocsHeader.svelte';
  import { DocsNav, type DocsPage } from '$lib/nav';
  import { KIT_GUIDE } from '$lib/sidebar';

  let { data } = $props();

  const place = $derived(DocsNav.current.places.get(page.url.pathname));
  const folder = $derived(DocsNav.current.folders.get(page.url.pathname));
  const kitGuide: DocsPage | undefined = $derived(
    page.params.path === 'packages/voxel-kit' ? DocsNav.current.start(KIT_GUIDE) : undefined
  );
  const outline = $derived(data.headings.filter((heading) => heading.depth >= 2));

  /** Copies a code block's text when its copy button is pressed, and shows "Copied" for a moment. Where the browser
   * refuses the clipboard, the older copy command copies the selected code instead. */
  function copyCode(article: HTMLElement): () => void {
    const onClick = (event: MouseEvent): void => {
      const button = (event.target as Element | null)?.closest<HTMLButtonElement>('.code-copy');
      const code = button?.closest('.code-block')?.querySelector('code:not(.code-prompt)');
      if (!button || !code) return;
      const done = (): void => {
        button.classList.add('copied');
        setTimeout(() => button.classList.remove('copied'), 1500);
      };
      navigator.clipboard.writeText(code.textContent ?? '').then(done, () => {
        const range = document.createRange();
        range.selectNodeContents(code);
        const selection = getSelection();
        selection?.removeAllRanges();
        selection?.addRange(range);
        // execCommand is deprecated, but it is the only copy left when the clipboard API is refused.
        if (document.execCommand('copy')) done();
        selection?.removeAllRanges();
      });
    };
    article.addEventListener('click', onClick);
    return () => article.removeEventListener('click', onClick);
  }
</script>

<DocsHeader title={data.title} />
<div class="@container/page">
  <div class="@min-docs-outline/page:grid-cols-[minmax(0,1fr)_14rem] grid gap-10">
    <div class="@container flex min-w-0 flex-col gap-10 pb-10">
      <article {@attach copyCode} class="markdown prose prose-lg">
        {@html data.html}
        {#if kitGuide}
          <p><a href={resolve(kitGuide.route)}>Component guide</a></p>
        {/if}
        {#if folder && !data.html}
          <ul>
            {#each folder.entries as entry (entry.route)}
              <li><a href={resolve(entry.route)}>{entry.label}</a></li>
            {/each}
          </ul>
        {/if}
      </article>
      {#if place?.previous || place?.next}
        <nav aria-label="Previous and next" class="grid grid-cols-2 gap-3 border-t border-line-faint pt-4">
          {#if place.previous}
            <a
              href={resolve(place.previous.route)}
              class="flex flex-col gap-0.5 rounded-md p-3 hover:bg-element-hover focus-visible:outline-2 focus-visible:outline-focus"
            >
              <span class="text-(length:--docs-small) text-fg-muted">Previous</span>
              <span>{place.previous.label}</span>
            </a>
          {/if}
          {#if place.next}
            <a
              href={resolve(place.next.route)}
              class="col-start-2 flex flex-col gap-0.5 rounded-md p-3 text-right hover:bg-element-hover focus-visible:outline-2 focus-visible:outline-focus"
            >
              <span class="text-(length:--docs-small) text-fg-muted">Next</span>
              <span>{place.next.label}</span>
            </a>
          {/if}
        </nav>
      {/if}
    </div>
    {#if outline.length > 1}
      <nav
        aria-labelledby="outline-heading"
        class="@min-docs-outline/page:block sticky top-[calc(var(--docs-app-bar-height)+var(--docs-title-height))] hidden max-h-[calc(100dvh-var(--docs-app-bar-height)-var(--docs-title-height)-var(--spacing)*8)] self-start overflow-y-auto pb-4"
      >
        <h2 id="outline-heading" class="pb-2 text-(length:--docs-small) text-fg-muted">On this page</h2>
        <ul class="flex flex-col gap-1.5 text-(length:--docs-small)">
          {#each outline as heading (heading.id)}
            <li>
              <a href="#{heading.id}" class={['block text-fg-muted hover:text-fg', heading.depth === 3 && 'pl-3']}
                >{heading.outline ?? heading.text}</a
              >
            </li>
          {/each}
        </ul>
      </nav>
    {/if}
  </div>
</div>
