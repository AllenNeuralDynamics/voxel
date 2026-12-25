<script module lang="ts">
  import { Button, DropdownMenu, Slider, Switch } from '@voxel/kit';
  import { ChevronDown } from '@voxel/kit/icons';
  import type { Pref } from '@voxel/kit/pref';

  export { choice, opacityControl, toggle };

  export function percent(value: unknown) {
    return typeof value === 'number' && value >= 5 && value <= 100 && value % 5 === 0;
  }
</script>

{#snippet opacityControl(pref: Pick<Pref<number>, 'get' | 'set' | 'reset'>, label: string, disabled = false)}
  <div>
    <button
      type="button"
      class="flex min-h-ui-sm w-full items-center justify-between rounded-xs select-none focus-visible:outline-2 focus-visible:outline-focus"
      aria-label="Opacity, reset to default"
      title={'Double-click to reset ' + label.toLowerCase()}
      onclick={(event) => {
        if (event.detail === 0 || event.detail === 2) pref.reset();
      }}>Opacity<span class="text-fg-muted tabular-nums">{pref.get()}%</span></button
    >
    <Slider
      aria-label={label}
      aria-valuetext={pref.get() + '%'}
      min={5}
      max={100}
      step={5}
      value={pref.get()}
      onChange={pref.set}
      {disabled}
    />
  </div>
{/snippet}

{#snippet toggle(label: string, pref: Pref<boolean> | undefined, disabled = false)}
  <label class="flex min-h-ui-sm items-center justify-between gap-3 has-disabled:text-fg-muted">
    {label}
    <Switch
      aria-label={label}
      disabled={disabled || !pref}
      value={pref?.get() ?? false}
      onChange={(on) => pref?.set(on)}
    />
  </label>
{/snippet}

{#snippet choice<T extends string>(
  label: string,
  options: readonly T[],
  pref: Pref<T>,
  portal: HTMLElement,
  disabled = false
)}
  <div class="flex items-center justify-between gap-2 has-disabled:text-fg-muted">
    {label}
    <DropdownMenu.Root>
      <DropdownMenu.Trigger {disabled}>
        {#snippet child({ props })}
          <Button
            {...props}
            variant="secondary"
            size="sm"
            class="w-24 justify-between *:grow *:justify-between"
            aria-label={label + ', ' + pref.get()}
          >
            {pref.get()}
            <ChevronDown class="size-3" aria-hidden="true" />
          </Button>
        {/snippet}
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end" portalProps={{ to: portal }} class="pointer-events-auto">
        <DropdownMenu.RadioGroup value={pref.get()} aria-label={label}>
          {#each options as option (option)}
            <DropdownMenu.RadioItem value={option} onSelect={() => pref.set(option)}>
              {option}
            </DropdownMenu.RadioItem>
          {/each}
        </DropdownMenu.RadioGroup>
      </DropdownMenu.Content>
    </DropdownMenu.Root>
  </div>
{/snippet}
