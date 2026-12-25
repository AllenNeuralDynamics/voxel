import { createContext } from 'svelte';

import type { Destination, Frame, Item } from './layout';

export const [getOverlay, provideOverlay] = createContext<{
  register(item: Item): () => void;
  frame(id: string): Frame | undefined;
  position(id: string): Item | undefined;
  readonly resizing: boolean;
  start(id: string, operation: 'move' | 'resize'): void;
  preview(x: number, y: number): void;
  move(id: string, to: Destination, step?: number): void;
  resize(dx: number, dy: number): void;
  reset(id: string): void;
  finish(commit: boolean): void;
}>();
