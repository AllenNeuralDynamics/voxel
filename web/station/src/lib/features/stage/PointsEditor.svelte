<script lang="ts">
  import type Konva from 'konva';
  import { untrack } from 'svelte';
  import { Circle, Group, Line, Text } from 'svelte-konva';

  import { getOutlineFocus } from '$lib/context.svelte';
  import type { Point as TaskPoint } from '$lib/core/spim.svelte';
  import type { SpecimenAxis } from '$lib/core/types';

  import { Plane } from './context';
  import { Geometry, type Point } from './geometry';

  interface Props {
    /** The outline's points, on the map's 2 axes. */
    points: TaskPoint[];
    axes: [SpecimenAxis, SpecimenAxis];
    /** Draws the hull through the points. */
    hull?: boolean;
    editable?: boolean;
    /** The side of the task's tiles in µm, for the size of the handles. */
    tileSide?: number;
    oncommit?: (points: TaskPoint[]) => void;
  }

  let { points, axes, hull = false, editable = false, tileSide, oncommit }: Props = $props();

  // The click area of a handle is this wide, however small it is drawn.
  const HIT_PX = 12;
  const ACTIVE_RADIUS = 4;
  const plane = Plane.get();
  const focus = getOutlineFocus();
  const radius = $derived(Geometry.dotRadius(tileSide === undefined ? Infinity : tileSide * plane.view.scale));
  const [h, v] = $derived(axes);
  const canEdit = $derived(editable && plane.interactionEnabled);
  let dragging = $state.raw<{ index: number; points: Point[] } | null>(null);
  const saved = $derived(points.map((point) => ({ x: point[h] ?? 0, y: point[v] ?? 0 })));
  const shown = $derived(dragging?.points ?? saved);
  const boundary = $derived(hull ? Geometry.hull(shown) : []);

  // A point picked in the task page's list comes into view. Only a new pick pans, so the view stays free to move.
  $effect(() => {
    const index = focus.picked;
    untrack(() => {
      const picked = index === null ? undefined : saved[index];
      const visible = plane.visibleBounds;
      if (picked && visible && !Geometry.contains(visible, picked)) plane.center(picked);
    });
  });

  function move(index: number, event: Konva.KonvaEventObject<MouseEvent | PointerEvent | TouchEvent>) {
    const point = plane.unproject({ x: event.target.x(), y: event.target.y() });
    const base = dragging?.points ?? saved;
    const next = base.map((current, i) => (i === index ? point : current));
    if (hull && Geometry.hull(next).length < 3) return;
    dragging = { index, points: next };
  }

  function finish(index: number, event: Konva.KonvaEventObject<MouseEvent | PointerEvent | TouchEvent>) {
    move(index, event);
    const edited = dragging?.points;
    dragging = null;
    plane.setCursor('grab');
    if (!edited || edited.every((point, i) => point.x === saved[i].x && point.y === saved[i].y)) return;
    oncommit?.(edited.map((point) => ({ [h]: point.x, [v]: point.y })));
  }
</script>

<svelte:window onkeydown={(event) => event.key === 'Escape' && (focus.picked = null)} />

{#if boundary.length >= 3}
  <Group {...Geometry.world(plane.view.scale)} listening={false}>
    <Line
      points={boundary.flatMap(({ x, y }) => [x, y])}
      closed
      stroke={plane.colors.accent}
      strokeWidth={1.5}
      dash={[4, 3]}
      strokeScaleEnabled={false}
    />
  </Group>
{/if}

<Group {...Geometry.screen(plane.view)}>
  {#each shown as point, index (index)}
    {@const at = plane.project(point)}
    {@const active = focus.hovered === index || focus.picked === index}
    {@const r = active ? ACTIVE_RADIUS : radius}
    <Text
      x={at.x + r + 1}
      y={at.y - r - 11}
      text={String(index + 1)}
      fontSize={11}
      fontFamily="IBM Plex Sans, ui-sans-serif, system-ui, sans-serif"
      fill={active ? plane.colors.accent : plane.colors.fgFaint}
      listening={false}
    />
    <Circle
      name="task-handle"
      x={at.x}
      y={at.y}
      radius={r}
      fill={active ? plane.colors.accent : plane.colors.floating}
      stroke={plane.colors.accent}
      strokeWidth={1.5}
      hitStrokeWidth={Math.max(1.5, HIT_PX - 2 * r)}
      draggable={canEdit}
      dragDistance={2}
      onpointerenter={() => {
        focus.hovered = index;
        if (plane.interactionEnabled) plane.setCursor(canEdit ? 'move' : 'pointer');
      }}
      onpointerleave={() => {
        if (focus.hovered === index) focus.hovered = null;
        if (!dragging) plane.setCursor('grab');
      }}
      onpointerclick={(event) => {
        event.cancelBubble = true;
        focus.picked = index;
      }}
      ondragstart={(event) => (event.cancelBubble = true)}
      ondragmove={(event) => move(index, event)}
      ondragend={(event) => finish(index, event)}
    />
  {/each}
</Group>
