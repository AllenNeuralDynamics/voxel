import { SvelteMap } from 'svelte/reactivity';

import { LinearAxis } from '$lib/core/device.svelte';
import type { InstrumentSession } from '$lib/core/session.svelte';
import { SpimSession } from '$lib/core/spim.svelte';
import type { Station } from '$lib/core/station.svelte';
import type { LivePicture, LivePlane, PlanePoint, SpecimenAxis } from '$lib/core/types';
import { Prefs } from '$lib/ui/prefs';

import type { AutoLevels, ChannelPrefs, Span } from './channel-prefs.svelte';
import { FrameArrivals } from './frame-arrivals.svelte';
import type { DecodedLiveFrame, LiveLayer, StagePosition } from './protocol';
import { type LiveDraw, LiveGpuRenderer } from './render';
import { LiveStream } from './stream';

/** A box in a plane, in µm from the stage position. */
export interface PlaneBox {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** 1 camera's newest histogram, over its whole range. */
export class LiveCamera {
  histogram = $state.raw<number[] | null>(null);
  validBits = $state(16);
  /** Where the stage was for the newest frame. */
  taken = $state.raw<StagePosition | null>(null);

  readonly maxValue = $derived(2 ** this.validBits - 1);

  /** The top of the highest bin that holds a pixel. */
  readonly dataMax = $derived.by(() => {
    const bins = this.histogram;
    if (!bins) return this.maxValue;
    const top = bins.findLastIndex((count) => count > 0);
    return Math.max(1, Math.round(((top + 1) * (this.maxValue + 1)) / bins.length));
  });

  constructor(readonly id: string) {}

  /** The value under which `percent` of the pixels fall. */
  percentile(percent: number): number {
    const bins = this.histogram;
    if (!bins) return percent <= 50 ? 0 : this.maxValue;
    const total = bins.reduce((sum, count) => sum + count, 0);
    let seen = 0;
    for (let index = 0; index < bins.length; index++) {
      seen += bins[index];
      if (seen >= total * (percent / 100)) return Math.round(((index + 1) * (this.maxValue + 1)) / bins.length);
    }
    return this.maxValue;
  }
}

/** The pan and zoom of 1 plane, shared by every panel that shows it. `center` is null while the pictures are centered. */
export class PlaneView {
  zoom = $state(1);
  center = $state.raw<PlanePoint | null>(null);

  readonly zoomed = $derived(this.zoom > 1);

  fit(): void {
    this.zoom = 1;
    this.center = null;
  }

  /** Centers the view at `center`, kept on `extent`, so an edge of the pictures can reach the middle of the panel. */
  moveTo(center: PlanePoint, extent: PlaneBox): void {
    this.center = [
      Math.min(extent.left + extent.width, Math.max(extent.left, center[0])),
      Math.min(extent.top + extent.height, Math.max(extent.top, center[1]))
    ];
  }
}

/** 1 plane in 1 panel, with the cameras drawn there. `planeKey` names the plane by its cameras. */
export interface LivePanel {
  key: string;
  planeKey: string;
  plane: LivePlane;
  cameras: string[];
}

/**
 * The open instrument's live image: the frames, kept on the GPU, and the panels that show them, 1 for each plane, or 1
 * for each camera of a plane when its channels go side by side.
 */
export class LiveView {
  static readonly AUTO_BLACK_PERCENT = 1;
  static readonly AUTO_WHITE_PERCENT = 99.99;
  static readonly #VIEWPORT_DELAY_MS = 100;

  readonly cameras = new SvelteMap<string, LiveCamera>();
  readonly arrivals = new FrameArrivals();
  readonly renderer: LiveGpuRenderer;
  /** Goes up with each frame uploaded, so the panels draw again. */
  frames = $state(0);
  error = $state<string | null>(null);

  readonly #station: Station;
  readonly #prefs: ChannelPrefs;
  readonly #stream: LiveStream;
  // Not reactive: a panel makes its plane's view while it is drawn.
  readonly #views = new Map<string, PlaneView>();
  readonly #viewportTimers = new Map<string, number>();
  readonly #onVisibility = (): void =>
    document.hidden ? this.arrivals.hide(performance.now()) : this.arrivals.show(performance.now());

  constructor(station: Station, stationId: string, prefs: ChannelPrefs) {
    this.#station = station;
    this.#prefs = prefs;
    this.renderer = new LiveGpuRenderer((message) => (this.error = message));
    const url = new URL(`/api/stations/${stationId}/feed/frames`, location.origin).toString().replace(/^http/, 'ws');
    this.#stream = new LiveStream(
      url,
      (frame) => void this.#show(frame),
      (message) => (this.error = message),
      (camera, layer) => this.#remove(camera, layer),
      () => this.#startOver()
    );
    document.addEventListener('visibilitychange', this.#onVisibility);
  }

  get session(): InstrumentSession | undefined {
    return this.#station.session ?? undefined;
  }

  get profileId(): string | undefined {
    return this.session?.activeProfile;
  }

  get planes(): LivePlane[] {
    return this.session?.live?.planes ?? [];
  }

  /** Each camera's channel in the active profile. */
  readonly channels: Map<string, string> = $derived.by(() => {
    const profile = this.profileId ? this.session?.instrument.state.profile(this.profileId) : undefined;
    return new Map(
      Object.entries(profile?.channels ?? {}).flatMap(([channel, byCamera]) =>
        Object.keys(byCamera).map((camera) => [camera, channel] as const)
      )
    );
  });

  /** Side by side, a panel for each camera that streams while an activity runs, and for every camera while none does. */
  readonly panels: LivePanel[] = $derived.by(() => {
    const split = Prefs.liveChannels.get() === 'split';
    const idle = (this.session?.activities.length ?? 0) === 0;
    return this.planes.flatMap((plane) => {
      const order = [...this.channels.keys()];
      const cameras = Object.keys(plane.pictures).toSorted((a, b) => order.indexOf(a) - order.indexOf(b));
      const planeKey = cameras.join(' ');
      if (!split) return [{ key: planeKey, planeKey, plane, cameras }];
      return cameras
        .filter((camera) => idle || this.streams(camera))
        .map((camera) => ({ key: `${planeKey}:${camera}`, planeKey, plane, cameras: [camera] }));
    });
  });

  /** Where the stage is now, as the axes last said. Null while an axis has not said. */
  get stage(): StagePosition | null {
    const session = this.session;
    const stage = session?.instrument.config?.stage;
    if (!session || !stage) return null;
    const at = (axis: SpecimenAxis) => session.device(stage[axis]?.device ?? '', LinearAxis)?.position;
    const [x, y, z] = [at('x'), at('y'), at('z')];
    return x === undefined || y === undefined || z === undefined ? null : { x, y, z };
  }

  view(planeKey: string): PlaneView {
    let view = this.#views.get(planeKey);
    if (!view) {
      view = new PlaneView();
      this.#views.set(planeKey, view);
    }
    return view;
  }

  /** The box around every picture of the plane. */
  static extent(plane: LivePlane): PlaneBox {
    const xs: number[] = [];
    const ys: number[] = [];
    for (const { corner, width, height } of Object.values(plane.pictures)) {
      for (const [s, t] of [
        [0, 0],
        [1, 0],
        [0, 1],
        [1, 1]
      ]) {
        xs.push(corner[0] + s * width[0] + t * height[0]);
        ys.push(corner[1] + s * width[1] + t * height[1]);
      }
    }
    const [left, top] = [Math.min(...xs), Math.min(...ys)];
    return { left, top, width: Math.max(...xs) - left, height: Math.max(...ys) - top };
  }

  /** For Auto: the columns at which the smallest picture, fitted into its panel by its own shape, shows biggest; on a
   * near tie, the fewest rows. `aspects` are each panel's width over height. */
  static columns(aspects: number[], width: number, height: number): number {
    if (aspects.length <= 1 || width <= 0 || height <= 0) return 1;
    const choices = aspects.map((_, index) => {
      const columns = index + 1;
      const rows = Math.ceil(aspects.length / columns);
      const [w, h] = [width / columns, height / rows];
      return { columns, rows, size: Math.min(...aspects.map((aspect) => Math.min(w, h * aspect))) };
    });
    const best = Math.max(...choices.map((choice) => choice.size));
    return choices.filter((choice) => choice.size >= best * 0.96).toSorted((a, b) => a.rows - b.rows)[0].columns;
  }

  /** Whether the preview includes the camera. Every camera of a kind with no choice of channels is in it. */
  inPreview(camera: string): boolean {
    const session = this.session;
    return !(session instanceof SpimSession) || session.previewChannels.includes(camera);
  }

  /** Whether frames of the camera arrive now: an activity runs, and a preview includes the camera. */
  streams(camera: string): boolean {
    const session = this.session;
    if (!session || session.activities.length === 0) return false;
    return session.activity('preview') === undefined || this.inPreview(camera);
  }

  channel(camera: string): string {
    return this.channels.get(camera) ?? camera;
  }

  color(camera: string): string {
    const profileId = this.profileId;
    return profileId ? this.#prefs.color(profileId, this.channel(camera), camera) : '#ffffff';
  }

  /** The saved levels, or auto levels from the newest histogram. */
  levels(camera: string): Span {
    const profileId = this.profileId;
    const saved = profileId ? this.#prefs.levels(profileId, this.channel(camera), camera) : undefined;
    if (saved) return saved;
    const found = this.cameras.get(camera);
    if (!found?.histogram) return [0, found?.maxValue ?? 65535];
    const auto = this.autoLevels(camera);
    const black = Math.min(Math.max(auto.floor, found.percentile(auto.black)), auto.ceiling - 1);
    return [black, Math.max(black + 1, Math.min(auto.ceiling, found.percentile(auto.white)))];
  }

  /** Whether the levels follow the image. */
  autoLeveled(camera: string): boolean {
    const profileId = this.profileId;
    return !profileId || this.#prefs.levels(profileId, this.channel(camera), camera) === undefined;
  }

  autoLevels(camera: string): AutoLevels {
    const profileId = this.profileId;
    const saved = profileId ? this.#prefs.autoLevels(profileId, this.channel(camera), camera) : undefined;
    return (
      saved ?? {
        black: LiveView.AUTO_BLACK_PERCENT,
        white: LiveView.AUTO_WHITE_PERCENT,
        floor: 0,
        ceiling: this.cameras.get(camera)?.maxValue ?? 65535
      }
    );
  }

  /** Keeps black under white and the floor under the ceiling. `undefined` goes back to the defaults. */
  setAutoLevels(camera: string, auto: AutoLevels | undefined): void {
    const profileId = this.profileId;
    if (!profileId) return;
    const kept: AutoLevels | undefined = auto && {
      black: Math.max(0, Math.min(auto.black, auto.white - 0.001)),
      white: Math.min(100, Math.max(auto.white, auto.black + 0.001)),
      floor: Math.max(0, Math.min(Math.round(auto.floor), Math.round(auto.ceiling) - 1)),
      ceiling: Math.max(Math.round(auto.floor) + 1, Math.round(auto.ceiling))
    };
    this.#prefs.setAutoLevels(profileId, this.channel(camera), camera, kept);
  }

  /** Keeps black under white, both inside the camera's range. `undefined` follows the image again. */
  setLevels(camera: string, levels: Span | undefined): void {
    const profileId = this.profileId;
    if (!profileId) return;
    const max = this.cameras.get(camera)?.maxValue ?? 65535;
    const kept: Span | undefined = levels && [
      Math.max(0, Math.min(Math.round(levels[0]), max - 1)),
      Math.max(Math.round(levels[0]) + 1, Math.min(Math.round(levels[1]), max))
    ];
    this.#prefs.setLevels(profileId, this.channel(camera), camera, kept);
  }

  /** The part of the intensity scale the histogram spans: the saved one, else up to the data or the white level. */
  window(camera: string): Span {
    const profileId = this.profileId;
    const saved = profileId ? this.#prefs.window(profileId, this.channel(camera), camera) : undefined;
    if (saved) return saved;
    return [0, Math.max(this.cameras.get(camera)?.dataMax ?? 65535, this.levels(camera)[1])];
  }

  /** Whether the range follows the data. */
  autoRanged(camera: string): boolean {
    const profileId = this.profileId;
    return !profileId || this.#prefs.window(profileId, this.channel(camera), camera) === undefined;
  }

  setWindow(camera: string, window: Span | undefined): void {
    const profileId = this.profileId;
    if (profileId) this.#prefs.setWindow(profileId, this.channel(camera), camera, window);
  }

  draws(plane: LivePlane, cameras: string[]): LiveDraw[] {
    const profileId = this.profileId;
    if (!profileId) return [];
    return cameras
      .filter((camera) => camera in plane.pictures)
      .map((camera) => ({
        camera,
        picture: this.#placed(plane, camera),
        levels: this.levels(camera),
        stops: this.#prefs.stops(profileId, this.channel(camera), camera)
      }));
  }

  /**
   * The camera's picture where it shows now. A camera that streams shows its newest frame where the picture lies: a
   * frame that followed the specimen would slide back until the next one came. A stopped camera's frame follows the
   * specimen as the stage moves.
   */
  #placed(plane: LivePlane, camera: string): LivePicture {
    const picture = plane.pictures[camera];
    if (this.streams(camera)) return picture;
    const taken = this.cameras.get(camera)?.taken;
    const now = this.stage;
    if (!taken || !now) return picture;
    const moved = { x: taken.x - now.x, y: taken.y - now.y, z: taken.z - now.z };
    const along = (axis: Record<SpecimenAxis, number>) => moved.x * axis.x + moved.y * axis.y + moved.z * axis.z;
    return { ...picture, corner: [picture.corner[0] + along(plane.right), picture.corner[1] + along(plane.down)] };
  }

  /** Asks the cameras for sharper pixels in `box`, a moment after the last call; null shows each whole picture. */
  requestViewport(planeKey: string, cameras: string[], box: PlaneBox | null): void {
    clearTimeout(this.#viewportTimers.get(planeKey));
    this.#viewportTimers.set(
      planeKey,
      window.setTimeout(() => {
        this.#viewportTimers.delete(planeKey);
        const asked = box && ([box.left, box.top, box.width, box.height] as [number, number, number, number]);
        this.session?.updateViewport(cameras, asked).catch(() => {
          // The planes changed while the call was on its way; the next pan or zoom asks again.
        });
      }, LiveView.#VIEWPORT_DELAY_MS)
    );
  }

  dispose(): void {
    document.removeEventListener('visibilitychange', this.#onVisibility);
    for (const timer of this.#viewportTimers.values()) clearTimeout(timer);
    this.#stream.dispose();
    this.renderer.dispose();
  }

  async #show(frame: DecodedLiveFrame): Promise<void> {
    this.arrivals.arrived(frame.camera, frame.layer, performance.now());
    if (!(await this.renderer.upload(frame))) return;
    let camera = this.cameras.get(frame.camera);
    if (!camera) {
      camera = new LiveCamera(frame.camera);
      this.cameras.set(frame.camera, camera);
    }
    camera.validBits = frame.source.valid_bits;
    camera.taken = frame.position;
    if (frame.histogram) camera.histogram = frame.histogram;
    this.frames++;
  }

  #remove(camera: string, layer: LiveLayer): void {
    this.renderer.remove(camera, layer);
    if (!this.renderer.header(camera, 'overview') && !this.renderer.header(camera, 'viewport')) {
      this.cameras.delete(camera);
    }
    this.frames++;
  }

  #startOver(): void {
    this.renderer.clear();
    this.cameras.clear();
    this.frames++;
  }
}
