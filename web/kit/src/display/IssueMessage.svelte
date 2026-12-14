<script lang="ts">
  import { describeChain, type Issue } from '../failures';
  import { cn } from '../utils/cn';

  interface Props {
    issue: Issue;
    /** A link to the place the issue is about, which the app builds from `issue.loc`. It shows after the sentence. */
    place?: { label: string; href: string } | null;
    class?: string;
  }

  let { issue, place = null, class: className }: Props = $props();
  const id = $props.id();
  let open = $state(false);
</script>

<!--
  1 issue: its sentence, which takes the text color around it, and the chain of the error behind it, cut at 3 lines.
  More, at the end of the sentence, shows the whole chain, the code, the place and the traceback. A flow element with
  a button in it: put it in a div, li or dd, not in a span, p, button or link.
-->
<div class={cn('min-w-0 wrap-break-word', className)}>
  <p>
    {issue.msg}
    {#if place}
      <a class="ml-1.5 text-fg-muted hover:text-fg hover:underline" href={place.href}>{place.label}</a>
    {/if}
    <button
      type="button"
      class="ml-1.5 cursor-pointer rounded-sm text-fg-muted hover:text-fg focus-visible:outline-2 focus-visible:outline-focus"
      aria-expanded={open}
      aria-controls={id}
      onclick={() => (open = !open)}>More<span class="sr-only">: {issue.msg}</span></button
    >
  </p>
  {#if issue.cause.length > 0}
    <p class={['text-fg-muted', !open && 'line-clamp-3']}>{describeChain(issue.cause)}</p>
  {/if}
  <div {id} hidden={!open}>
    <dl class="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3">
      <dt class="text-fg-muted">Code</dt>
      <dd class="font-mono text-fg">{issue.code}</dd>
      {#if issue.loc.length > 0}
        <dt class="text-fg-muted">Place</dt>
        <dd class="font-mono text-fg">{issue.loc.join('.')}</dd>
      {/if}
    </dl>
    {#if issue.detail}
      <pre class="mt-1 overflow-x-auto font-mono text-xs whitespace-pre-wrap text-fg-muted">{issue.detail}</pre>
    {/if}
  </div>
</div>
