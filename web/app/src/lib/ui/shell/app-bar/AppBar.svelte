<script lang="ts">
  import type { Snippet } from 'svelte';

  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import { Breadcrumb, Button, DropdownMenu, RadioBar } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { Check, Ellipsis } from '@voxel/kit/icons';

  import type { Action, AppBarContent, Crumb, CrumbItem } from './app-bar.svelte';

  let {
    content,
    start,
    overflowFirst,
    end,
    class: className
  }: {
    /** Without page content, the bar just spaces the two ends. */
    content?: AppBarContent;
    start?: Snippet;
    /** A trailing group that moves to More before ordinary actions. */
    overflowFirst?: { bar: Snippet; menu: Snippet };
    /** Persistent controls render once, outside the measured row. */
    end?: Snippet;
    class?: string;
  } = $props();

  // Fold order: status, trailing group, actions, choices, middle crumbs, primary action.
  const STEPS = [0, 1, 2, 3, 4, 5, 6];
  const crumbs = $derived(content?.crumbs ?? []);
  const tools = $derived(content?.tools);
  const status = $derived(content?.status);
  const actions = $derived(content?.actions ?? []);
  const canFold = $derived(
    !!status || !!overflowFirst || crumbs.length > 1 || actions.some((action) => folds(action, 6))
  );

  let room = $state(0);
  let widths = $state<number[]>([]);
  const step = $derived(canFold ? (STEPS.find((at) => (widths[at] ?? Infinity) <= room) ?? STEPS.length - 1) : 0);

  function folds(action: Action, at: number): boolean {
    if ('bar' in action && action.menu === undefined) return false;
    if (action.primary) return at >= 6;
    return at >= ('options' in action ? 4 : 3);
  }
</script>

{#snippet siblingRow(sibling: CrumbItem)}
  {@const open = sibling.href === page.url.pathname}
  <DropdownMenu.Item
    class={cn(open && 'bg-element-selected data-highlighted:bg-element-selected')}
    onclick={() => goto(sibling.href)}
  >
    <span class="min-w-0 flex-1 truncate">{sibling.label}</span>
    {@render sibling.trailing?.()}
    {#if open}<Check class="size-4 shrink-0" aria-hidden="true" />{/if}
  </DropdownMenu.Item>
{/snippet}

{#snippet crumb(item: Crumb, index: number)}
  {#if start || index > 0}<Breadcrumb.Separator>/</Breadcrumb.Separator>{/if}
  <Breadcrumb.Item class={cn(index === crumbs.length - 1 && 'min-w-0')}>
    {#if 'items' in item}
      <DropdownMenu.Root>
        <DropdownMenu.Trigger
          class="flex h-ui-sm min-w-0 items-center rounded-md px-2 text-fg hover:bg-element-hover data-[state=open]:bg-element-hover"
        >
          <span class="truncate">{item.label}</span>
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="start" sideOffset={6} class="min-w-56">
          {#each item.items as sibling (sibling.href)}
            {@render siblingRow(sibling)}
          {/each}
        </DropdownMenu.Content>
      </DropdownMenu.Root>
    {:else if 'href' in item}
      <Breadcrumb.Link href={item.href} class="truncate px-1 text-fg-muted">{item.label}</Breadcrumb.Link>
    {:else}
      <Breadcrumb.Page class="truncate px-1 text-fg">{item.label}</Breadcrumb.Page>
    {/if}
  </Breadcrumb.Item>
{/snippet}

{#snippet hiddenCrumbs(hidden: Crumb[])}
  {#if start}<Breadcrumb.Separator>/</Breadcrumb.Separator>{/if}
  <Breadcrumb.Item>
    <DropdownMenu.Root>
      <DropdownMenu.Trigger
        class="grid size-ui-sm place-items-center rounded-md text-fg-muted hover:bg-element-hover hover:text-fg data-[state=open]:bg-element-hover"
        aria-label="More levels"
      >
        <Ellipsis class="size-4" />
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="start" sideOffset={6} class="min-w-48">
        {#each hidden as level (level.label)}
          {#if 'items' in level}
            <DropdownMenu.Sub>
              <DropdownMenu.SubTrigger>{level.label}</DropdownMenu.SubTrigger>
              <DropdownMenu.SubContent class="min-w-48">
                {#each level.items as sibling (sibling.href)}
                  {@render siblingRow(sibling)}
                {/each}
              </DropdownMenu.SubContent>
            </DropdownMenu.Sub>
          {:else}
            <DropdownMenu.Item disabled={!('href' in level)} onclick={() => 'href' in level && goto(level.href)}
              >{level.label}</DropdownMenu.Item
            >
          {/if}
        {/each}
      </DropdownMenu.Content>
    </DropdownMenu.Root>
  </Breadcrumb.Item>
{/snippet}

{#snippet inBar(action: Action)}
  {#if 'bar' in action}
    {@render action.bar()}
  {:else if 'options' in action}
    <RadioBar
      aria-label={action.label}
      options={action.options}
      value={action.value}
      onChange={action.onChange}
      display={action.formatLabel}
      disabled={action.disabled}
    />
  {:else}
    <Button
      variant={action.primary ? 'default' : 'secondary'}
      size="md"
      class="text-base"
      disabled={action.disabled}
      onclick={action.onclick}
    >
      {#if action.icon}<action.icon class={['size-4', action.danger && 'text-danger-fg']} aria-hidden="true" />{/if}
      {action.label}
    </Button>
  {/if}
{/snippet}

{#snippet inMenu(action: Action)}
  {#if 'bar' in action}
    {@render action.menu?.()}
  {:else if 'options' in action}
    <DropdownMenu.Group>
      <DropdownMenu.GroupHeading class="text-fg-muted">{action.label}</DropdownMenu.GroupHeading>
      <DropdownMenu.RadioGroup value={action.value} onValueChange={action.onChange}>
        {#each action.options as option (option)}
          <DropdownMenu.RadioItem value={option} disabled={action.disabled} closeOnSelect={false}>
            {action.formatLabel?.(option) ?? option}
          </DropdownMenu.RadioItem>
        {/each}
      </DropdownMenu.RadioGroup>
    </DropdownMenu.Group>
  {:else}
    <DropdownMenu.Item
      variant={action.danger ? 'destructive' : 'default'}
      disabled={action.disabled}
      onclick={action.onclick}
    >
      {#if action.icon}<action.icon class="size-4" aria-hidden="true" />{/if}
      {action.label}
    </DropdownMenu.Item>
  {/if}
{/snippet}

<!-- `live` is the visible copy; the others are only measured. -->
{#snippet row(at: number, live: boolean)}
  {@const shown = actions.filter((action) => !folds(action, at))}
  {@const folded = actions.filter((action) => folds(action, at))}
  <Breadcrumb.Root class={cn('flex min-w-0', !live && 'shrink-0', live && !tools && 'w-0 flex-1')}>
    <Breadcrumb.List class="gap-0 text-base">
      {#if at >= 5 && crumbs.length > 1}
        {@render hiddenCrumbs(crumbs.slice(0, -1))}
        {@render crumb(crumbs[crumbs.length - 1], crumbs.length - 1)}
      {:else}
        {#each crumbs as item, index (index)}
          {@render crumb(item, index)}
        {/each}
      {/if}
    </Breadcrumb.List>
  </Breadcrumb.Root>
  {#if tools}
    <div class={['flex min-w-0 items-center gap-2', live ? 'flex-1' : 'flex-auto']}>{@render tools(live)}</div>
  {:else}
    <span class="min-w-3"></span>
  {/if}
  {#if status}
    <span
      class="flex shrink-0 items-center gap-1.5 text-fg-muted"
      title={at >= 1 ? status.label : undefined}
      aria-label={at >= 1 ? status.label : undefined}
      role={at >= 1 ? 'img' : undefined}
    >
      <status.icon class="size-4" aria-hidden="true" />
      {#if at < 1}<span class="whitespace-nowrap">{status.label}</span>{/if}
    </span>
  {/if}
  {#each shown as action, index (index)}
    <div class="flex shrink-0 items-center">{@render inBar(action)}</div>
  {/each}
  {#if overflowFirst && at < 2}{@render overflowFirst.bar()}{/if}
  {#if folded.length > 0 || (overflowFirst && at >= 2)}
    <DropdownMenu.Root>
      <DropdownMenu.Trigger>
        {#snippet child({ props })}
          <Button {...props} variant="secondary" size="icon" class="shrink-0" aria-label="More actions">
            <Ellipsis class="size-4" />
          </Button>
        {/snippet}
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end" sideOffset={6} class="min-w-52">
        {#each folded as action, index (index)}
          {#if index > 0 && ('options' in action || 'options' in folded[index - 1])}
            <DropdownMenu.Separator />
          {/if}
          {@render inMenu(action)}
        {/each}
        {#if overflowFirst && at >= 2}
          {#if folded.length > 0}<DropdownMenu.Separator />{/if}
          {@render overflowFirst.menu()}
        {/if}
      </DropdownMenu.Content>
    </DropdownMenu.Root>
  {/if}
{/snippet}

<div class={cn('app-bar min-w-0 px-inset', !content && 'gap-2', className)}>
  {@render start?.()}
  {#if content}
    <div class="flex h-full min-w-0 flex-1 items-center gap-2">
      <!-- Keep the action buttons at their intrinsic size. The title and end controls can shrink. -->
      <div class={['relative flex h-full flex-auto items-center gap-2', tools && 'min-w-0']} bind:clientWidth={room}>
        {@render row(step, true)}
        {#if canFold}
          <!-- Clip the measurement rows so they cannot make the page scroll sideways. -->
          <div class="pointer-events-none invisible absolute inset-0 overflow-hidden" aria-hidden="true" inert>
            {#each STEPS as at (at)}
              <div class="absolute top-0 left-0 flex h-full w-max items-center gap-2" bind:offsetWidth={widths[at]}>
                {@render row(at, false)}
              </div>
            {/each}
          </div>
        {/if}
      </div>
      {@render end?.()}
    </div>
  {:else}
    <span class="min-w-3 flex-1"></span>
    {@render end?.()}
  {/if}
</div>
