<script lang="ts">
  import { page } from '$app/state';
  import LinkRows from '$lib/shell/LinkRows.svelte';
  import PlainPage from '$lib/shell/PlainPage.svelte';

  const notFound = $derived(page.status === 404);
  const heading = $derived(
    page.error?.links ? page.error.message : notFound ? 'Page not found' : 'Something went wrong'
  );
  const links = $derived(page.error?.links ?? [{ label: 'Station', href: '/' }]);
</script>

<PlainPage label={String(page.status)} {heading}>
  {#if !notFound && page.error?.message}<p class="mb-6 text-lg text-fg-muted">{page.error.message}</p>{/if}
  <LinkRows rows={links} />
</PlainPage>
