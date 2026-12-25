import { createSubscriber } from 'svelte/reactivity';
import { devicePixelRatio } from 'svelte/reactivity/window';

import type { ImageBounds } from '../geometry/plane';
import type { Draw, Renderer } from './renderer';
/** Main views and navigators share the device. Each canvas owns its size and subscription. */
export function liveCanvas(
  renderer: Renderer,
  read: () => {
    draws: readonly Draw[];
    width: number;
    height: number;
    box: ImageBounds;
    scale?: number;
  }
) {
  return (canvas: HTMLCanvasElement) => {
    const track = createSubscriber((notify) => renderer.onChange(notify));
    $effect(() => {
      const { draws, width, height, box, scale } = read();
      if (width <= 0 || height <= 0) return;
      track();
      const ratio = devicePixelRatio.current ?? 1;
      const [w, h] = [Math.round(width * ratio), Math.round(height * ratio)];
      if (canvas.width !== w || canvas.height !== h) [canvas.width, canvas.height] = [w, h];
      renderer.render(canvas, draws, box, scale === undefined ? undefined : scale / ratio);
    });
    return () => renderer.release(canvas);
  };
}
