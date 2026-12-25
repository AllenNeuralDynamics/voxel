<script lang="ts">
  import type { Face } from '../../axes';
  import type { GizmoStyle } from '../../controls/gizmo/geometry';
  import Gizmo from '../../controls/gizmo/Gizmo.svelte';
  import * as Overlay from '../../overlay';
  import { allOrientations, type NamedOrientation } from '../camera/orientations';
  import { useFeature } from '../controls/display.svelte';
  import { gizmoAxes } from './gizmo';

  const viewer = useFeature('gizmo');
  let {
    variant = viewer.view.display.gizmo,
    edge = 'top',
    align = 'end',
    ...item
  }: Overlay.IntrinsicItemProps & { variant?: GizmoStyle } = $props();
  const canOrbit = $derived(viewer.tools.includes('orbit'));
  const faces = $derived.by(() => {
    const map = new Map<Face, NamedOrientation>();
    for (const preset of allOrientations(viewer.orientations)) if (preset.face) map.set(preset.face, preset);
    return map;
  });
  const rotation = $derived(viewer.camera.rotation);
  const axes = $derived(gizmoAxes(rotation));
</script>

<Overlay.Item id="gizmo" label="orientation gizmo" {edge} {align} {...item}>
  {#if canOrbit || viewer.orientations.length > 1}
    <Gizmo
      {axes}
      {variant}
      navigation={{
        views: faces,
        select: viewer.setOrientation,
        focus: () => viewer.canvas.focus({ preventScroll: true }),
        orbit: canOrbit ? viewer.orbitBy : undefined
      }}
    />
  {/if}
</Overlay.Item>
