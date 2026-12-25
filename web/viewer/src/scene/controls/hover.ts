type Point = readonly [number, number];

/** Keep the label near the point where the user paused, including at canvas edges. */
export function tooltipPosition([x, y]: Point, width: number, height: number, paneWidth: number, paneHeight: number) {
  function place(pointer: number, size: number, space: number) {
    const gap = 14;
    const inset = 8;
    const after = pointer + gap;
    const before = pointer - gap - size;
    const preferAfter = after + size <= space - inset || (before < inset && pointer < space / 2);
    return Math.max(inset, Math.min(preferAfter ? after : before, space - inset - size));
  }

  return { left: place(x, width, paneWidth), top: place(y, height, paneHeight) };
}
