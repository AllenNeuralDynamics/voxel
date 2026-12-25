<script lang="ts">
  import type { Snippet } from 'svelte';

  import type { Face, Plane } from '../../axes';
  import {
    axisTips,
    cubeBounds,
    cubeFaces,
    hubSize,
    tipRadius,
    tipThreshold,
    type Axis,
    type GizmoStyle
  } from './geometry';

  /** Without navigation the gizmo is an indicator and the underlying image receives all input. */
  interface Navigation {
    views: ReadonlyMap<Face, { id: string; plane?: Plane }>;
    select(id: string): void;
    focus(): void;
    orbit?: (dx: number, dy: number) => void;
  }

  let {
    axes,
    variant = 'cube',
    navigation
  }: {
    axes: Axis[];
    variant?: GizmoStyle;
    navigation?: Navigation;
  } = $props();

  const canOrbit = $derived(!!navigation?.orbit);
  const hybrid = $derived(variant === 'axes');
  const lines = $derived(axisTips(axes).sort((a, b) => a.axis.depth - b.axis.depth));
  const faces = $derived(cubeFaces(axes, hybrid ? hubSize : undefined));
  // Fit the drawing to the dock while reserving a stable area for the entire orbit.
  const span = 84;
  const bounds = $derived(variant === 'cube' ? cubeBounds(axes) : { width: span, height: span });

  function snap(id?: string) {
    if (!id || !navigation) return;
    navigation.select(id);
    navigation.focus();
  }

  // Capture on the SVG, since the face under the pointer can disappear mid-orbit.
  let drag: { id: number; x: number; y: number; view?: string } | undefined;
  let rotating = $state(false);

  function start(event: PointerEvent & { currentTarget: SVGSVGElement }) {
    if (event.button !== 0 || drag) return;
    const target = event.target instanceof Element ? event.target.closest('[data-view]') : null;
    const view = target?.getAttribute('data-view') ?? undefined;
    event.preventDefault();
    event.currentTarget.setPointerCapture(event.pointerId);
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, view };
  }

  function move(event: PointerEvent) {
    if (!drag || drag.id !== event.pointerId) return;
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    if (!rotating && Math.hypot(dx, dy) < 3) return;
    rotating = true;
    drag.x = event.clientX;
    drag.y = event.clientY;
    navigation?.orbit?.(dx, dy);
  }

  function finish(event: PointerEvent) {
    if (!drag || drag.id !== event.pointerId) return;
    if (event.type === 'pointerup') {
      if (!rotating) snap(drag.view);
      else if (canOrbit) navigation?.focus();
    }
    drag = undefined;
    rotating = false;
  }
</script>

{#snippet target(face: Face, content: Snippet, hasTip = false)}
  {#if navigation}
    {@const view = navigation.views.get(face)}
    {@const enabled = !!view}
    {@const label = view ? view.plane + ' view from ' + face : 'View from ' + face}
    <g
      role="button"
      data-view={view?.id}
      tabindex={hasTip ? undefined : enabled ? 0 : -1}
      aria-hidden={hasTip || undefined}
      aria-label={label}
      aria-disabled={!enabled}
      onclick={(event) => {
        if (event.detail === 0) snap(view?.id);
      }}
      onkeydown={(event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          snap(view?.id);
        }
      }}
    >
      <title>{label}</title>
      {@render content()}
    </g>
  {:else}
    {@render content()}
  {/if}
{/snippet}

{#if variant !== 'off'}
  <div class="compass">
    <svg
      class="orientation"
      class:rotating={rotating && canOrbit}
      class:orbit={canOrbit}
      class:passive={!navigation}
      data-gizmo={variant}
      viewBox={`${-bounds.width / 2} ${-bounds.height / 2} ${bounds.width} ${bounds.height}`}
      style:width={(100 * bounds.width) / span + '%'}
      style:height={(100 * bounds.height) / span + '%'}
      role={navigation ? 'group' : 'img'}
      aria-label={navigation
        ? 'Camera orientation'
        : 'Image orientation, ' + faces.map(({ axis }) => axis.plane).join(' and ')}
      onpointerdown={navigation ? start : undefined}
      onpointermove={navigation ? move : undefined}
      onpointerup={navigation ? finish : undefined}
      onpointercancel={navigation ? finish : undefined}
      onlostpointercapture={navigation ? finish : undefined}
    >
      {#if hybrid}
        {#each lines as { axis, x, y } (axis.name)}
          <g data-axis={axis.name} aria-hidden="true">
            <line x1="0" y1="0" x2={-x} y2={-y} opacity="0.38" />
            <line x1="0" y1="0" x2={x} y2={y} stroke-width="1.6" opacity={axis.depth < -0.1 ? 0.87 : 1} />
          </g>
        {/each}
        {#each lines as { axis, x, y, hitRadius } (axis.name)}
          {#snippet tail()}
            <g data-axis={axis.name} transform="translate({-x} {-y})">
              <circle class="tip" r="1.9" opacity="0.68" />
              <circle r={Math.min(9, hitRadius)} fill="transparent" />
            </g>
          {/snippet}
          {@render target(axis.negative, tail)}
          {#snippet tip()}
            {@const offset = Math.max(0, hitRadius - 9)}
            <g data-axis={axis.name} transform="translate({x} {y})">
              <circle class="tip" r={tipRadius} />
              <circle cx={offset * axis.ux} cy={offset * axis.uy} r={hitRadius} fill="transparent" />
            </g>
          {/snippet}
          {@render target(axis.positive, tip)}
        {/each}
      {/if}
      <!-- Draw faces last so the hub takes precedence over the tips' transparent hit areas. -->
      {#each faces as face (face.axis.name)}
        {@const points = face.corners.map(([x, y]) => x + ',' + y).join(' ')}
        {#snippet side()}
          <polygon
            data-axis={face.axis.name}
            {points}
            class:reverse={face.reverse}
            style:--hub-tint={hybrid ? 85 * Math.max(0, 1 - face.axis.length / tipThreshold) + '%' : undefined}
          />
          {#if !hybrid && face.facing > 0.39}
            <text transform="translate({face.x} {face.y}) rotate({face.tilt})" font-size={11 + 2 * face.facing ** 5}
              >{face.axis.plane}</text
            >
          {/if}
        {/snippet}
        {@render target(face.face, side, hybrid && face.axis.length > tipThreshold)}
      {/each}
    </svg>
  </div>
{/if}

<style>
  .compass {
    --size: clamp(4rem, 13cqi, 5.25rem);
    width: var(--size);
    height: var(--size);
    display: grid;
    grid-template: 100% / 100%;
    place-items: var(--overlay-y) var(--overlay-x);
    pointer-events: none;
  }
  .orientation {
    pointer-events: auto;
    touch-action: none;
    color: var(--on-image, var(--fg));
    overflow: visible;
    font-size: 14px;
    font-weight: 600;
    text-anchor: middle;
    stroke-linecap: round;
    stroke-linejoin: round;
    fill: currentColor;
  }
  .passive {
    pointer-events: none;
    touch-action: auto;
  }
  .orbit {
    cursor: grab;
  }
  [data-axis='X'] {
    color: var(--image-x, var(--danger-fg));
    --shade: 13%;
  }
  [data-axis='Y'] {
    color: var(--image-y, var(--success-fg));
    --shade: 27%;
  }
  [data-axis='Z'] {
    color: var(--image-z, var(--accent-fg));
    --shade: 43%;
  }
  line {
    stroke: currentColor;
  }
  text {
    pointer-events: none;
    dominant-baseline: central;
  }
  polygon[data-axis] {
    --strength: 45%;
    --base-face: color-mix(in srgb, currentColor var(--strength), var(--image-bg, var(--canvas)));
    --axis-face: oklch(from var(--base-face) l calc(c * 1.3) h);
    --face: var(--axis-face);
    fill: var(--face);
    stroke: var(--on-image-muted, var(--fg-muted));
    stroke-width: 1;
  }
  polygon.reverse {
    --strength: 24%;
    /* Keep the darker side distinct even when the cube is only a few pixels wide. */
    --axis-face: oklch(from var(--base-face) l calc(c * 2) calc(h + 38));
  }
  [data-gizmo='axes'] polygon[data-axis] {
    --neutral-face: color-mix(in srgb, var(--on-image, var(--fg)) var(--shade), var(--image-bg, var(--canvas)));
    --face: color-mix(in srgb, var(--axis-face) var(--hub-tint), var(--neutral-face));
  }
  [role='button'][aria-disabled='false'] {
    cursor: pointer;
  }
  .rotating,
  .rotating [role='button'] {
    cursor: grabbing;
  }
  [role='button']:focus-visible {
    outline: none;
  }
  [role='button']:focus-visible polygon,
  .orientation:not(.rotating) [aria-disabled='false']:hover polygon {
    fill: color-mix(in srgb, var(--on-image, var(--fg)) 15%, var(--face));
    stroke: var(--on-image, var(--fg));
  }
  [role='button']:focus-visible .tip,
  .orientation:not(.rotating) [aria-disabled='false']:hover .tip {
    r: 4px;
    stroke: var(--on-image, var(--fg));
  }
  @container (height < 18rem) {
    .compass {
      --size: 4rem;
    }
  }
</style>
