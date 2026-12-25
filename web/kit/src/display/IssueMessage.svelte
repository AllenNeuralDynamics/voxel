<script lang="ts">
  import type { Snippet } from 'svelte';

  import CopyButton from '../controls/CopyButton.svelte';
  import { describeChain, type Issue } from '../failures';
  import { ChevronDown } from '../icons';
  import { cn } from '../utils/cn';

  interface Props {
    issue: Issue;
    /** A link to the place the issue is about, which the app builds from `issue.loc`. It is the Place value. */
    place?: { label: string; href: string } | null;
    /** 1 icon button, such as Dismiss, on the sentence's first line, left of the chevron. */
    action?: Snippet;
    class?: string;
  }

  let { issue, place = null, action, class: className }: Props = $props();

  // The place as a path, so it does not look like the dotted code.
  const path = $derived(issue.loc.join(' › '));

  // A drag that selects the sentence ends in a click, which would open the details too.
  function keepSelection(event: MouseEvent): void {
    if (getSelection()?.toString()) event.preventDefault();
  }
</script>

<!--
  1 issue: its sentence, which takes the text color around it, then its code, with a copy button, and its place. A
  click on the sentence's line shows the chain of the error behind it and the traceback, between the line and the
  code; its text can still be selected. The code starts where the sentence starts, and its copy button sits under the
  chevron. A flow element: put it in a div, li or dd, not in a span, p, button or link.
-->
<div class={cn('relative min-w-0 wrap-break-word', className)}>
  <details>
    <summary
      class="-mx-1.5 -my-0.5 grid cursor-pointer list-none grid-cols-[minmax(0,1fr)_auto] gap-x-2 rounded-sm px-1.5 py-0.5 hover:bg-element-hover focus-visible:outline-2 focus-visible:outline-focus [&::-webkit-details-marker]:hidden"
      onclick={keepSelection}
    >
      <!-- With an action, the sentence leaves room for it: its button and a gap on each side. -->
      <span class={action && 'pr-[calc(var(--ui-xs)+var(--spacing)*2)]'}>{issue.msg}</span>
      <span class="grid h-lh w-3.5 place-items-center text-fg-muted">
        <ChevronDown class="size-3.5 -rotate-90 transition-transform [[open]>summary_&]:rotate-0" aria-hidden="true" />
      </span>
    </summary>
    {#if issue.cause.length > 0}
      <p class="text-fg-muted">{describeChain(issue.cause)}</p>
    {/if}
    {#if issue.detail}
      <pre class="mt-1 overflow-x-auto font-mono text-xs whitespace-pre-wrap text-fg-muted">{issue.detail}</pre>
    {/if}
  </details>
  {#if action}
    <!-- Out of the summary, which cannot hold a button. Its center is on the first line, 3 spaces left of the chevron. -->
    <span class="absolute top-[calc(0.5lh-var(--ui-xs)/2)] right-6.5 flex">{@render action()}</span>
  {/if}
  <div class="mt-0.5 grid grid-cols-[minmax(0,1fr)_auto] gap-x-2 font-mono text-xs/[inherit] text-fg-muted">
    <span><span class="sr-only">{'Code: '}</span>{issue.code}</span>
    <span class="relative h-lh w-3.5">
      <CopyButton
        text={issue.code}
        label="Copy code"
        class="absolute top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2"
      />
    </span>
  </div>
  {#if issue.loc.length > 0}
    <p class="mt-0.5 text-sm text-fg-muted">
      <span class="sr-only">Place: </span>
      {#if place}
        <a class="underline underline-offset-2 hover:text-fg" href={place.href} title={path}>
          {place.label}
        </a>
      {:else}
        {path}
      {/if}
    </p>
  {/if}
</div>
