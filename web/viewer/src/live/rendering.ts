import type { DeviceIssue } from '../gpu/device';
import type { Images } from './images';
import { Renderer } from './renderer';

interface Shared {
  renderer: Renderer;
  issue?: DeviceIssue | null;
  viewers: Set<(issue: DeviceIssue | null) => void>;
}

const renderers = new WeakMap<Images, Shared>();

/** One upload per layer regardless of the number of grids, panels and navigators. */
export function acquireRenderer(images: Images, status: (issue: DeviceIssue | null) => void) {
  let shared = renderers.get(images);
  if (!shared) {
    const renderer = new Renderer(images, (issue) => {
      entry.issue = issue;
      for (const update of entry.viewers) update(issue);
    });
    const entry: Shared = { renderer, viewers: new Set() };
    shared = entry;
    renderers.set(images, entry);
  }
  const current = shared;
  const update = (issue: DeviceIssue | null) => status(issue);
  current.viewers.add(update);
  if (current.issue !== undefined) update(current.issue);
  return {
    renderer: current.renderer,
    release() {
      if (!current.viewers.delete(update) || current.viewers.size) return;
      renderers.delete(images);
      current.renderer.dispose();
    }
  };
}
