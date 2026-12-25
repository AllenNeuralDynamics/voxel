import type { StagePosition } from '$lib/api/feed/frames';
import { randomId } from '@voxel/kit/random-id';

import { SPECIMEN_AXES, type Span, type SpecimenAxis } from './config';
import { LinearAxis } from './device';
import type { InstrumentSession } from './session.svelte';

function byAxis<T>(value: (axis: SpecimenAxis) => T) {
  return { x: value('x'), y: value('y'), z: value('z') };
}

// A move, its rejection (same id without a position), or a halt (null). These are display updates only.
type TargetUpdate = { id: string; position?: Partial<StagePosition> } | null;

/** Physical stage of one open instrument. All coordinates and travel limits are in µm. */
export class Stage {
  readonly #session: InstrumentSession;
  #channel?: BroadcastChannel;
  readonly #requests = $state<Partial<Record<SpecimenAxis, { id: string; value: number }>>>({});

  constructor(session: InstrumentSession) {
    this.#session = session;
  }

  readonly #devices = $derived.by(() => {
    const config = this.#session.instrument.config?.stage;
    return byAxis((axis) => {
      const id = config?.[axis]?.device;
      return id ? this.#session.device(id, LinearAxis) : undefined;
    });
  });

  readonly canHalt = $derived(SPECIMEN_AXES.some((axis) => this.#devices[axis] !== undefined));
  readonly moving = $derived(SPECIMEN_AXES.some((axis) => this.#devices[axis]?.isMoving));
  readonly position = $derived(byAxis((axis) => this.#devices[axis]?.position));
  readonly target = $derived(byAxis((axis) => this.#requests[axis]?.value));
  readonly limits = $derived(byAxis((axis) => this.#devices[axis]?.limits));
  readonly specimen = $derived.by(() => {
    const config = this.#session.instrument.config?.stage;
    return byAxis((axis): Span | undefined => {
      const range = config?.[axis]?.specimen;
      return range ? [Math.min(...range), Math.max(...range)] : this.limits[axis];
    });
  });

  /** Individual axes can report before a complete position is available to seed a task. */
  get completePosition(): StagePosition | undefined {
    const { x, y, z } = this.position;
    return x === undefined || y === undefined || z === undefined ? undefined : { x, y, z };
  }

  /** The feed carries position and motion. Station and detached Live share the targets they request. */
  trackTargets() {
    const channel = new BroadcastChannel(`voxel-stage-${this.#session.id}`);
    this.#channel = channel;
    channel.onmessage = (event: MessageEvent<TargetUpdate>) => this.#receive(event.data);
    for (const axis of SPECIMEN_AXES) {
      $effect(() => {
        const request = this.#requests[axis];
        if (!request) return;
        let started = false;
        $effect(() => {
          if (this.#devices[axis]?.isMoving) started = true;
          else if (started) delete this.#requests[axis];
        });
        // A short move can finish between feed samples. Expire it even if idle samples keep arriving.
        const timer = setTimeout(() => {
          if (!started && this.#requests[axis] === request) delete this.#requests[axis];
        }, 1000);
        return () => clearTimeout(timer);
      });
    }
    return () => {
      channel.close();
      this.#channel = undefined;
    };
  }

  #receive(update: TargetUpdate) {
    for (const axis of SPECIMEN_AXES) {
      const value = update?.position?.[axis];
      if (update && value !== undefined) this.#requests[axis] = { id: update.id, value };
      else if (!update || this.#requests[axis]?.id === update.id) delete this.#requests[axis];
    }
  }

  #announce(update: TargetUpdate) {
    this.#receive(update);
    this.#channel?.postMessage(update);
  }

  /** Submit the axes together so the instrument can validate the whole move first. */
  async move(position: Partial<StagePosition>): Promise<void> {
    const id = randomId();
    this.#announce({ id, position: { ...position } });
    try {
      await this.#session.command('move_stage', position);
    } catch (error) {
      this.#announce({ id });
      throw error;
    }
  }

  /** Start every halt immediately and let the caller report each failure independently. */
  halt(): Promise<void>[] {
    const requests = SPECIMEN_AXES.flatMap((axis) => {
      const device = this.#devices[axis];
      return device ? [device.halt()] : [];
    });
    this.#announce(null);
    return requests;
  }
}
