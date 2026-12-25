/** Remember keyboard focus on entry. A later shortcut can change :focus-visible. */
export function canvasFocus(canvas: HTMLCanvasElement, signal: AbortSignal) {
  // A portalled menu can restore focus after a pointer click with :focus-visible still set.
  const doc = canvas.ownerDocument;
  const capture = { capture: true, signal };
  let fromPointer = false;
  doc.addEventListener('pointerdown', () => (fromPointer = true), capture);
  doc.addEventListener('keydown', () => (fromPointer = false), capture);

  function clear() {
    delete canvas.dataset.keyboardFocus;
  }

  canvas.addEventListener(
    'focus',
    () => canvas.toggleAttribute('data-keyboard-focus', !fromPointer && canvas.matches(':focus-visible')),
    { signal }
  );
  canvas.addEventListener('blur', clear, { signal });
  doc.defaultView?.addEventListener('blur', clear, { signal });
  signal.addEventListener('abort', clear, { once: true });

  return function focusFromPointer() {
    canvas.focus({ preventScroll: true });
    clear();
  };
}
