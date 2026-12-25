import { quatd, vec3d } from 'wgpu-matrix';

import type { Camera } from './camera.ts';

export function interpolate(a: Camera, b: Camera, t: number): Camera {
  return {
    center: vec3d.lerp(a.center, b.center, t),
    rotation: quatd.slerp(a.rotation, b.rotation, t),
    scale: a.scale * (b.scale / a.scale) ** t
  };
}

export function animation(update: (camera: Camera) => void) {
  let handle = 0;
  let destination: Camera | undefined;
  function stop() {
    cancelAnimationFrame(handle);
    destination = undefined;
  }
  function start(from: Camera, to: Camera) {
    stop();
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
      update(to);
      return;
    }
    destination = to;
    const startTime = performance.now();
    function tick(now: number) {
      const t = Math.min(1, Math.max(0, (now - startTime) / 300));
      update(t === 1 ? to : interpolate(from, to, t * t * (3 - 2 * t)));
      if (t < 1) handle = requestAnimationFrame(tick);
      else destination = undefined;
    }
    handle = requestAnimationFrame(tick);
  }
  return {
    start,
    stop,
    get destination() {
      return destination;
    }
  };
}
