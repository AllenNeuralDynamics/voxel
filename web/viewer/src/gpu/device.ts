export async function requestDevice(): Promise<GPUDevice> {
  const adapter = await navigator.gpu?.requestAdapter();
  if (!adapter) throw new Error('WebGPU unavailable');
  return adapter.requestDevice();
}

export type DeviceIssue = 'unsupported' | 'unavailable' | 'disconnected';

interface Resource {
  lost: Promise<unknown>;
  dispose(): void;
}

/** Retry a lost device, but never let a late device outlive its owner. */
export function watchDevice<T extends Resource>(
  open: () => Promise<T>,
  update: (resource: T | undefined, issue: DeviceIssue | null) => void,
  retries = 1
) {
  let disposed = false;
  let active: T | undefined;

  async function start(remaining: number) {
    let resource: T;
    try {
      resource = await open();
    } catch (error) {
      if (disposed) return;
      console.warn('WebGPU unavailable', error);
      update(undefined, globalThis.navigator?.gpu ? 'unavailable' : 'unsupported');
      return;
    }
    if (disposed) {
      resource.dispose();
      return;
    }
    active = resource;
    update(resource, null);
    await resource.lost;
    if (disposed) return;
    active = undefined;
    resource.dispose();
    update(undefined, 'disconnected');
    if (!disposed && remaining > 0) void start(remaining - 1);
  }

  void start(retries);
  return () => {
    if (disposed) return;
    disposed = true;
    active?.dispose();
  };
}
