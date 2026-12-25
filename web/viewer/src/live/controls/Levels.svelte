<script lang="ts">
  import { Button, Tooltip } from '@voxel/kit';

  import { histogramPath, histogramWheelDelta, zoomHistogram } from '../histogram';
  import type { Image } from '../images';

  let { image }: { image: Image } = $props();
  const uid = $props.id();
  const name = $derived(image.label);
  const maximum = $derived(image.maximum);
  const range = $derived(image.range);
  const auto = $derived(image.settings.levels === undefined);
  const levels = $derived(image.levels);
  const percent = (value: number) => Math.max(0, Math.min(100, (100 * (value - range[0])) / (range[1] - range[0])));
  const area = $derived(histogramPath(image.histogram, maximum, range[0], range[1]));
  const black = $derived(percent(levels[0]));
  const white = $derived(percent(levels[1]));
  let plot: HTMLDivElement;
  let editing = $state<number>();
  let draft = $state('');
  let initial = '';
  let dragging = $state<number>();

  function set(index: number, value: number) {
    if (!Number.isFinite(value)) return;
    const [low, high] = levels;
    const v = Math.round(value);
    image.setLevels(
      index === 0 ? [Math.max(0, Math.min(v, high - 1)), high] : [low, Math.min(maximum, Math.max(low + 1, v))]
    );
  }

  function fraction(x: number) {
    const rect = plot.getBoundingClientRect();
    return Math.max(0, Math.min(1, (x - rect.left) / rect.width));
  }

  function move(event: PointerEvent, index: number) {
    if (dragging !== index) return;
    set(index, range[0] + fraction(event.clientX) * (range[1] - range[0]));
  }

  function wheel(event: WheelEvent) {
    const delta = histogramWheelDelta(event);
    if (!delta) return;
    event.preventDefault();
    image.setRange(zoomHistogram(range, maximum, fraction(event.clientX), delta));
  }
</script>

<div class="well">
  <div class="plot" role="presentation" bind:this={plot} onwheel={wheel} ondblclick={() => image.setLevels(undefined)}>
    <Tooltip.Root delayDuration={650} disableHoverableContent disabled={dragging !== undefined}>
      <Tooltip.Trigger tabindex={-1}>
        {#snippet child({ props })}
          <div {...props} class="size-full">
            <svg viewBox="0 0 144 40" preserveAspectRatio="none" aria-hidden="true" class="block size-full">
              <defs>
                <clipPath id={uid}><rect x={black * 1.44} width={(white - black) * 1.44} height="40" /></clipPath>
              </defs>
              <path d={area} fill="var(--on-image-muted)" />
              <path d={area} fill={image.stops.at(-1)} clip-path="url(#{uid})" />
            </svg>
          </div>
        {/snippet}
      </Tooltip.Trigger>
      <Tooltip.Content sideOffset={6}>Shift + scroll to zoom</Tooltip.Content>
    </Tooltip.Root>
    {#each ['black', 'white'] as which, i (which)}
      <span
        class="level"
        class:white={i === 1}
        style:left="{i === 0 ? black : white}%"
        role="slider"
        tabindex="0"
        aria-label="{name} {which} level"
        aria-valuemin={i === 0 ? 0 : levels[0] + 1}
        aria-valuemax={i === 0 ? levels[1] - 1 : maximum}
        aria-valuenow={levels[i]}
        onpointerdown={(event) => {
          if (event.button !== 0) return;
          event.currentTarget.setPointerCapture(event.pointerId);
          dragging = i;
        }}
        onpointermove={(event) => move(event, i)}
        onlostpointercapture={() => (dragging = undefined)}
        onkeydown={(event) => {
          const step = event.shiftKey ? 10 : 1;
          switch (event.key) {
            case 'ArrowRight':
            case 'ArrowUp':
              set(i, levels[i] + step);
              break;
            case 'ArrowLeft':
            case 'ArrowDown':
              set(i, levels[i] - step);
              break;
            case 'Home':
              set(i, 0);
              break;
            case 'End':
              set(i, maximum);
              break;
            default:
              return;
          }
          event.preventDefault();
          event.stopPropagation();
        }}><svg viewBox="0 0 8 10" aria-hidden="true"><path d="M4 1 7 4V9H1V4Z" /></svg></span
      >
    {/each}
  </div>
  <div class="numbers">
    {#each ['black', 'white'] as which, i (which)}
      {#if i === 1}
        <Button
          variant="quiet"
          size="xs"
          class="px-1.5 text-xs text-fg-muted aria-pressed:bg-tint aria-pressed:text-fg"
          aria-label="Auto levels for {name}"
          aria-pressed={auto}
          title={auto ? 'Hold current levels' : 'Follow the image'}
          onclick={() => image.setLevels(auto ? [...levels] : undefined)}>Auto</Button
        >
      {/if}
      <input
        class="min-w-0 rounded-xs font-mono text-xs text-fg-muted hover:text-fg focus-visible:outline-1 focus-visible:outline-focus"
        class:text-right={i === 1}
        value={editing === i ? draft : levels[i]}
        inputmode="numeric"
        autocomplete="off"
        aria-label="{name} {which} value"
        onfocus={() => {
          initial = String(levels[i]);
          draft = initial;
          editing = i;
        }}
        oninput={(event) => (draft = event.currentTarget.value)}
        onblur={() => {
          // Tabbing through the fields must leave automatic levels enabled.
          if (editing === i && draft.trim() && draft.trim() !== initial) set(i, Number(draft));
          editing = undefined;
        }}
        onkeydown={(event) => {
          if (event.key === 'Escape') {
            editing = undefined;
            event.currentTarget.blur();
          }
          if (event.key === 'Enter') event.currentTarget.blur();
        }}
      />
    {/each}
  </div>
</div>

<style>
  .well {
    min-height: 0;
    display: flex;
    flex-direction: column;
  }
  .numbers {
    display: flex;
    align-items: center;
    gap: 1px;
    margin-inline: -0.15rem;
  }
  .numbers input {
    flex: 1 1 0;
    height: var(--ui-xs);
  }
  .plot {
    position: relative;
    min-height: 0;
    flex: 1;
    margin-bottom: 0.65rem;
    border-radius: var(--radius-xs);
    background: var(--image-bg);
  }
  .level {
    position: absolute;
    top: 0;
    bottom: -7px;
    width: 12px;
    transform: translateX(-50%);
    cursor: ew-resize;
    touch-action: none;
    color: var(--on-image-muted);
  }
  .level::before {
    content: '';
    position: absolute;
    left: 50%;
    height: calc(100% - 7px);
    width: 1px;
    background: currentColor;
  }
  .level svg {
    position: absolute;
    top: calc(100% - 7px);
    left: 2.5px;
    width: 7px;
    stroke: currentColor;
    fill: var(--image-bg);
  }
  .white svg {
    fill: currentColor;
  }
  .level:hover,
  .level:focus-visible,
  .level:active {
    color: var(--on-image);
    z-index: 1;
  }
</style>
