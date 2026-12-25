import type { VisitStatus } from '$lib/api/generated';
import type { RGB, Scene, Segment } from '@voxel/viewer';

import type { AcquisitionImage, Volume } from '../../models/acquisition.ts';
import { collectedTransforms, footprint, footprintGroups, type Footprint } from '../../models/geometry.ts';
import { tiledAxes, type PathSegment, type SpimPlan } from '../../models/instrument/plan.ts';
import { describeVolume } from '../acquisition.ts';

export interface PlannedImage extends Footprint {
  index: number;
  task: string;
  profile: string;
  profiles: string;
  zone: string;
  camera: string;
  box?: VolumeBox;
  visits: number[];
}

/** Keep each visit pickable. Only coincident boxes at the same stop share a displayed color. */
export function plannedImages(plan: SpimPlan): PlannedImage[] {
  const visits: PlannedImage[][] = plan.volumes.map(() => []);
  for (const stop of plan.stops) {
    // Zone numbers are local to each task. The planner has already resolved stage-follow rules.
    const zone =
      Object.entries(stop.zone.devices)
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([device, position]) => device + ' ' + position)
        .join(', ') || 'Default';
    for (const group of footprintGroups([...plan.images(stop)])) {
      const indices = [...new Set(group.map(({ index }) => index))];
      const profiles = [...new Set(indices.map((i) => plan.volumes[i].profile))].sort().join(' + ');
      for (const { index, transform, camera } of group) {
        const { task, profile } = plan.volumes[index];
        visits[index].push({ index, camera, ...footprint(transform), task, profile, profiles, zone, visits: indices });
      }
    }
  }
  return visits.flat();
}

function* hitImages(images: readonly PlannedImage[], hits: readonly Scene.Hit[]) {
  for (const hit of hits) {
    if (hit.layerId !== 'planned') continue;
    const image = images[hit.index];
    if (image && String(image.index) === hit.itemId) yield image;
  }
}

/** Tasks at different depths can share a stage destination. Keep the frontmost hit for each task. */
export function taskChoices(images: readonly PlannedImage[], hits: readonly Scene.Hit[]) {
  const tasks = new Map<string, PlannedImage>();
  for (const image of hitImages(images, hits)) {
    if (!tasks.has(image.task)) tasks.set(image.task, image);
  }
  return [...tasks.values()];
}

/** The frontmost image names each distinct stage destination. A camera's
 * footprint can be offset from the stop, and the scan axis stays put. */
export function volumeDestinations(plan: SpimPlan, images: readonly PlannedImage[], hits: readonly Scene.Hit[]) {
  const [a, b] = tiledAxes(plan.scan);
  const seen = new Set<string>();
  const destinations = [];
  for (const image of hitImages(images, hits)) {
    const volume = plan.volumes[image.index];
    if (!volume || volume.task !== image.task || volume.profile !== image.profile) continue;
    const { at } = volume;
    const key = at[a] + ',' + at[b];
    if (seen.has(key)) continue;
    seen.add(key);
    destinations.push({ image, point: { [a]: at[a], [b]: at[b] } });
  }
  return destinations;
}

interface PathLine {
  task: string;
  link: boolean;
  segments: Segment[];
}

/** Batch a task's solid lines so Scene.Lines draws coincident passes only once.
 * Keep the incoming move and scan addressable together for volume hover. */
export function plannedPath(plan: SpimPlan, include: (kind: PathSegment['kind']) => boolean) {
  const lines: PathLine[] = [];
  const visits: PathLine[][] = [];
  for (const { kind, start, end, to } of plan.path()) {
    if (!include(kind) || (start.x === end.x && start.y === end.y && start.z === end.z)) continue;
    const segment: Segment = [
      [start.x, start.y, start.z],
      [end.x, end.y, end.z]
    ];
    const task = plan.volumes[to].task;
    const link = kind === 'next-task';
    const last = lines.at(-1);
    if (last && last.task === task && !link && !last.link) last.segments.push(segment);
    else lines.push({ task, link, segments: [segment] });
    (visits[to] ??= []).push({ task, link, segments: [segment] });
  }
  return { lines, visits };
}

/** Geometry is computed per camera before coincident shapes are batched for drawing.
 * Keep every visit addressable, even when a later profile covers the same tile. */
export function volumeBoxes(volumes: readonly Volume[]) {
  const boxes: VolumeBox[] = [];
  const collected: VolumeBox[] = [];
  let acquiredCount = 0;
  for (const { index, visit, report, images } of volumes) {
    const base = {
      id: String(index),
      index,
      task: visit.task,
      profile: visit.profile,
      status: report.status,
      order: acquiredCount
    };
    const start = collected.length;
    for (const group of footprintGroups(images.map((row) => ({ row, transform: row.image.transform })))) {
      const members = group.map(({ row }) => row);
      const expected = { ...base, ...footprint(group[0].transform), images: members };
      boxes.push(expected);
      if (members.every(({ report }) => report.coverage === 'completed')) {
        collected.push(expected);
        continue;
      }
      // A reverse scan progresses from frame zero along its signed frame step.
      // The writer's dropped ranges can split one camera into several disjoint spans.
      const pieces = members.flatMap((row) =>
        Array.from(collectedTransforms(row.image), (transform) => ({ row, transform }))
      );
      for (const part of footprintGroups(pieces)) {
        collected.push({ ...base, ...footprint(part[0].transform), images: part.map(({ row }) => row) });
      }
    }
    if (collected.length > start) acquiredCount++;
  }
  return { boxes, collected, acquiredCount };
}

export interface VolumeBox extends Footprint {
  id: string;
  index: number;
  task: string;
  profile: string;
  status: VisitStatus;
  order: number;
  images: AcquisitionImage[];
}

export const modes = ['Progress', 'Task', 'Profile', 'Zone'] as const;
export type ColorBy = (typeof modes)[number];

/** Color is a presentation choice. A failed visit can still have a full image. */
export function coverageTone({ images }: VolumeBox) {
  if (images.some(({ image, report }) => image.file && report.storage === 'failed')) return 'Write failed';
  if (images.some(({ report }) => report.coverage === 'gaps')) return 'Gaps';
  if (images.some(({ report }) => report.coverage === 'partial')) return 'Partial';
  if (images.some(({ report }) => report.coverage === 'collecting')) return 'Collecting';
  if (!images.some(({ image }) => image.frames_collected)) return 'Planned';
  return 'Collected';
}

const lightColors = {
  Planned: '#607da0',
  Collecting: '#0668da',
  Collected: '#128758',
  Partial: '#b9671b',
  Gaps: '#a54b29',
  'Write failed': '#c12f46'
};
const darkColors = {
  Planned: '#819ab9',
  Collecting: '#509fff',
  Collected: '#66cc9c',
  Partial: '#ffba62',
  Gaps: '#fc9261',
  'Write failed': '#ff8389'
};

export function progressColors(light: boolean) {
  return light ? lightColors : darkColors;
}

function outlinePalette(light: boolean): Record<VisitStatus, RGB> {
  const colors = progressColors(light);
  return {
    pending: rgb(colors.Planned),
    running: rgb(colors.Collecting),
    completed: rgb(colors.Collected),
    failed: rgb(colors['Write failed']),
    interrupted: rgb(colors.Partial),
    cancelled: rgb(light ? '#77648c' : '#b699d4'),
    skipped: rgb(light ? '#777980' : '#9aa2ae')
  };
}

const lightOutlines = outlinePalette(true);
const darkOutlines = outlinePalette(false);

export function outlineColor(box: VolumeBox, light: boolean): RGB {
  return (light ? lightOutlines : darkOutlines)[box.status];
}

export function orderColor(index: number, count: number): RGB {
  const t = index / Math.max(1, count - 1);
  return [0.32 + 0.68 * t, 0.61 + 0.21 * t, 1 - 0.7 * t];
}

/** Use the frozen transforms for the running acquisition. Planner-only labels are
 * available only for matching visits and cameras, never inferred from their location. */
export function liveImages(planned: PlannedImage[], volumes: readonly Volume[]) {
  const byVisit = Map.groupBy(planned, (image) => image.index);
  const { boxes, collected } = volumeBoxes(volumes);
  function annotate(box: VolumeBox): PlannedImage {
    const { index, task, profile, images } = box;
    const match = byVisit
      .get(index)
      ?.find(
        (item) => item.task === task && item.profile === profile && images.some(({ camera }) => camera === item.camera)
      );
    return {
      ...box,
      camera: images[0].camera,
      profiles: match?.profiles ?? profile,
      zone: match?.zone ?? 'Unknown',
      visits: match?.visits ?? [index],
      box
    };
  }
  return { expected: boxes.map(annotate), collected: collected.map(annotate) };
}

/** Keep the profiles in visit order. Profile-first tasks can return to a tile much later. */
export function volumeReadout(
  plan: SpimPlan,
  { task, visits, box, profile }: PlannedImage,
  volumes?: readonly Volume[]
) {
  const first = visits[0];
  const last = visits[visits.length - 1];
  const numbers = last - first + 1 === visits.length ? `${first}–${last}` : visits.join(', ');
  const profiles = [...new Set(visits.map((i) => volumes?.[i]?.visit.profile ?? plan.volumes[i]?.profile ?? profile))];
  const status =
    box && volumes
      ? visits.length === 1
        ? describeVolume(volumes[first]).label
        : visits.filter((i) => volumes[i]?.report.status === 'completed').length +
          ' of ' +
          visits.length +
          ' visits completed'
      : undefined;
  return {
    task,
    volumes: visits.length === 1 ? `Volume ${first}` : `Volumes ${numbers}`,
    profiles: profiles.join(', '),
    status
  };
}

export function rgb(hex: string): RGB {
  const value = parseInt(hex.slice(1), 16);
  return [(value >> 16) / 255, ((value >> 8) & 255) / 255, (value & 255) / 255];
}

export function volumeColors(
  images: PlannedImage[],
  mode: ColorBy,
  light: boolean,
  zones: string[],
  zoneSlots = new Map<string, number>()
) {
  if (mode === 'Progress') {
    const colors = progressColors(light);
    const palette = new Map(Object.entries(colors).map(([label, hex]) => [label, rgb(hex)]));
    const tones = new Set<string>(['Planned', 'Collecting', 'Collected']);
    for (const { box } of images) if (box) tones.add(coverageTone(box));
    return {
      legend: images.some((image) => image.box) ? Object.entries(colors).filter(([label]) => tones.has(label)) : [],
      color: (image: PlannedImage) => palette.get(image.box ? coverageTone(image.box) : 'Planned')!
    };
  }
  const field = mode === 'Task' ? 'task' : mode === 'Profile' ? 'profiles' : 'zone';
  const palette =
    mode === 'Zone' && zones.length
      ? zones
      : light
        ? ['#125fa4', '#b9671b', '#128758', '#8352c3', '#b7445d', '#147e96']
        : ['#91c8ff', '#eeb26f', '#66cc9c', '#bc9aed', '#ec8a99', '#6db7ca'];
  const labels = [...new Set(images.map((image) => image[field]))].sort();
  const legend = labels.map((label, i) => {
    if (mode === 'Zone') {
      if (!zoneSlots.has(label)) zoneSlots.set(label, zoneSlots.size);
      i = zoneSlots.get(label)!;
    }
    return [label, palette[i % palette.length]];
  });
  const colors = new Map(legend.map(([label, hex]) => [label, rgb(hex)]));
  return { legend, color: (image: PlannedImage) => colors.get(image[field])! };
}
