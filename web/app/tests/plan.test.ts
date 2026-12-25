import assert from 'node:assert/strict';
import { test } from 'node:test';

import { imageCorners } from '../src/lib/models/geometry.ts';
import {
  followAxis,
  followThresholds,
  previewSource,
  SpimPlan,
  thresholdRange,
  type CameraFootprint,
  type Iteration,
  type PlanEdit,
  type PlanLayout,
  type PlannedTask,
  type Region,
  type SpimTask
} from '../src/lib/models/instrument/plan.ts';
import { followPosition } from '../src/lib/models/instrument/state.ts';
import {
  cameraRectangles,
  captureGrid,
  clickedPosition,
  footprintsAt,
  stageIndicator,
  stageMove,
  withinTravel
} from '../src/lib/ui/spatial/stage-motion.ts';
import { editRegion, projectGrips, taskRegion } from '../src/lib/ui/spatial/task-regions.ts';
import {
  plannedImages,
  plannedPath,
  taskChoices,
  volumeColors,
  volumeDestinations,
  volumeReadout
} from '../src/lib/ui/spatial/volumes.ts';
import { projectDividers, zoneSlices } from '../src/lib/ui/spatial/zone-dividers.ts';
import { PlanPreview } from '../src/routes/stations/[stationId]/(workspace)/instruments/[instrument]/run/preview.ts';

const frame: CameraFootprint = {
  camera: 'left',
  origin_um: { x: 1, y: -2, z: 3 },
  row_um: { x: 0, y: 0, z: 1 },
  column_um: { x: 1, y: -2, z: 0 },
  size_px: { rows: 4, columns: 6 }
};

const planned: PlannedTask = {
  scan: {
    start_um: 10,
    reverse_start_um: { green: 11, red: 10 },
    frames: { green: 3, red: 1 },
    spacing_um: { green: 0.5, red: 2 }
  },
  axis_values_um: { y: [20, 30], z: [40] },
  stops: [
    [1, 0, 0],
    [0, 0, 1]
  ],
  zones: [
    { devices: { lens: 'a' }, cameras: { green: { left: 'a' }, red: { left: 'a' } } },
    { devices: { lens: 'b' }, cameras: { green: { left: 'b' }, red: { left: 'b' } } }
  ],
  overlap: {}
};

function task(id: string, iteration: Iteration): Pick<SpimTask, 'id' | 'profiles' | 'path' | 'iteration'> {
  return { id, iteration, profiles: ['green', 'red'], path: { scan: { x: 'alternate' }, tiles: { kind: 'as_given' } } };
}

test('a preview replaces only affected tasks, renumbers subsequent visits and preserves the live source', () => {
  const tasks = [task('a', 'position_major'), task('b', 'profile_major')];
  const live = { planned: () => planned, footprint: () => frame };
  const changed: PlannedTask = { ...planned, stops: [[0, 0, 0]] };
  const source = previewSource(live, { tasks: { a: changed }, footprints: { a: { ...frame, camera: 'new' } } });
  const preview = new SpimPlan('x', tasks, source);
  assert.deepEqual(
    preview.stops.map((s) => s.volumes),
    [
      [0, 1],
      [2, 4],
      [3, 5]
    ]
  );
  assert.equal(source.footprint('a')?.camera, 'new');
  assert.equal(source.footprint('b'), frame);
  assert.equal(new SpimPlan('x', tasks, live).volumes.length, 8);
});

test('a busy planner samples the newest drag coordinate and a late result cannot revive a cancelled preview', async () => {
  const requests: PlanEdit[] = [];
  const first = Promise.withResolvers<PlanLayout>();
  const last = Promise.withResolvers<PlanLayout>();
  const sent = Promise.withResolvers<void>();
  const shown: (PlanLayout | undefined)[] = [];
  const preview = new PlanPreview(
    (edit) => {
      requests.push(edit);
      if (requests.length === 1) return first.promise;
      sent.resolve();
      return last.promise;
    },
    (value) => shown.push(value)
  );
  const threshold = (at: number): PlanEdit => ({
    positions: { side: { axis: 'x', at: [at], order: ['L', 'R'], margin: 0 } }
  });
  preview.update(threshold(1));
  preview.update(threshold(2));
  preview.update(threshold(3));
  assert.deepEqual(requests, [threshold(1)]);
  const layout = { tasks: { a: planned }, footprints: { a: frame } };
  first.resolve(layout);
  await sent.promise;
  assert.deepEqual(requests, [threshold(1), threshold(3)]);
  preview.clear();
  last.resolve(layout);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.deepEqual(shown, [layout, undefined]);
});

test('a preview survives a successful save until publication, and a rejected save clears it', async () => {
  const layout = { tasks: { a: planned }, footprints: { a: frame } };
  let shown: PlanLayout | undefined;
  const preview = new PlanPreview(
    async () => layout,
    (value) => (shown = value)
  );
  const edit: PlanEdit = {
    task_id: 'a',
    region: { outline: { kind: 'explicit_points', points: [{ y: 0, z: 0 }] }, bounds: [0, 10] }
  };
  preview.update(edit);
  await new Promise((resolve) => setTimeout(resolve, 0));
  const saving = preview.commit(Promise.resolve());
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(shown, layout);
  preview.clear();
  await saving;
  assert.equal(shown, undefined);
  preview.update(edit);
  await new Promise((resolve) => setTimeout(resolve, 0));
  assert.equal(shown, layout);
  await assert.rejects(preview.commit(Promise.reject(new Error('Edit failed'))), /Edit failed/);
  assert.equal(shown, undefined);
});

test('stops retain their visit indices across iteration orders and tasks without plans', () => {
  const plan = new SpimPlan(
    'x',
    [task('a', 'profile_major'), task('waiting', 'position_major'), task('b', 'position_major')],
    {
      planned: (id) => (id === 'waiting' ? undefined : planned),
      footprint: () => undefined
    }
  );
  assert.deepEqual(
    plan.stops.map((stop) => [stop.task, stop.index, stop.volumes]),
    [
      ['a', 0, [0, 2]],
      ['a', 1, [1, 3]],
      ['b', 0, [4, 5]],
      ['b', 1, [6, 7]]
    ]
  );
  assert.deepEqual(
    plan.volumes.map((v) => v.profile),
    ['green', 'green', 'red', 'red', 'green', 'red', 'green', 'red']
  );
  assert.deepEqual(
    plan.volumes.map((v) => v.spacing),
    [0.5, -0.5, 2, -2, 0.5, 2, -0.5, -2]
  );
  assert.deepEqual(
    plan.stops.map((stop) => stop.zone.devices.lens),
    ['a', 'b', 'a', 'b']
  );
});

test('a reverse sweep uses its resolved first exposure for the path and image but keeps the stage reference', () => {
  const source = { ...planned, scan: { ...planned.scan, reverse_start_um: { green: 11.25, red: 10 } } };
  const plan = new SpimPlan('x', [task('a', 'profile_major')], { planned: () => source, footprint: () => frame });
  const [green, red] = [...plan.images(plan.stops[1])];
  const scan = [...plan.path()].find((segment) => segment.kind === 'scan' && segment.to === green.index)!;
  assert.equal(scan.start.x, 11.25);
  assert.equal(scan.end.x, 10.25);
  assert.deepEqual(plan.volumes[green.index].at, { x: 10, y: 20, z: 40 });
  assert.deepEqual(green.transform, {
    origin: { x: 12.25, y: 18, z: 43 },
    shape: [3, 4, 6],
    steps: [{ x: -0.5, y: 0, z: 0 }, frame.row_um, frame.column_um]
  });
  const corners = imageCorners(green.transform);
  assert.deepEqual(corners[0], { x: 11.75, y: 19, z: 42.5 });
  assert.deepEqual(corners[4], { x: 10.75, y: 19, z: 42.5 });
  const single = imageCorners(red.transform);
  assert.deepEqual(single.slice(0, 4), single.slice(4));
  assert.deepEqual(single[0], { x: 10.5, y: 19, z: 42.5 });
});

test('paths connect exposure positions in visit order across reverse scans, profile returns and task changes', () => {
  const plan = new SpimPlan('x', [task('a', 'profile_major'), task('b', 'position_major')], {
    planned: () => planned,
    footprint: () => undefined
  });
  const path = [...plan.path()];
  assert.deepEqual(
    path.filter((s) => s.kind !== 'scan').map((s) => s.kind),
    ['next-stop', 'next-stop', 'next-stop', 'next-task', 'next-profile', 'next-stop', 'next-profile']
  );
  assert.deepEqual(path[1], {
    kind: 'next-stop',
    from: 0,
    to: 1,
    start: { x: 11, y: 30, z: 40 },
    end: { x: 11, y: 20, z: 40 }
  });
  assert.deepEqual(path[2].end, { x: 10, y: 20, z: 40 });
  for (const [i, segment] of path.entries()) {
    if (i) assert.deepEqual(segment.start, path[i - 1].end);
  }
});

test('path filters retain original moves and visit indices without bridging hidden scans', () => {
  const first = task('a', 'position_major');
  const second = { ...task('b', 'position_major'), profiles: ['green'] };
  const plan = new SpimPlan('z', [first, second], {
    planned: () => ({ ...planned, axis_values_um: { x: [20, 30], y: [40] } }),
    footprint: () => frame
  });
  const { lines, visits } = plannedPath(plan, (kind) => kind !== 'scan');
  assert.deepEqual(
    lines.map((line) => line.link),
    [false, true, false]
  );
  assert.deepEqual(visits[1][0].segments, [
    [
      [30, 40, 11],
      [30, 40, 10]
    ]
  ]);
  assert.deepEqual(visits[4][0].segments, [
    [
      [20, 40, 10],
      [30, 40, 10]
    ]
  ]);
  assert.deepEqual(visits[5][0].segments, [
    [
      [30, 40, 11],
      [20, 40, 10]
    ]
  ]);
  const all = plannedPath(plan, () => true);
  assert.equal(all.visits[5].length, 2);
  assert.equal(all.visits[1].length, 1); // A single frame has no sweep.
});

test('missing footprints leave the zone and visit order intact until the camera reports', () => {
  const frames = new Map([['a', frame]]);
  const plan = new SpimPlan('x', [task('a', 'position_major')], {
    planned: () => planned,
    footprint: (id) => frames.get(id)
  });
  assert.deepEqual(
    [...plan.images(plan.stops[0])].map((image) => image.index),
    [0, 1]
  );
  assert.deepEqual([...plan.images(plan.stops[1])], []);
  frames.set('b', { ...frame, origin_um: { x: 5, y: 0, z: 10 } });
  const images = [...plan.images(plan.stops[1])];
  assert.deepEqual(
    images.map((img) => img.index),
    [2, 3]
  );
  assert.deepEqual(images[0].transform.origin, { x: 16, y: 20, z: 50 });
});

test('planned ranges include the tilted detector and both sweep directions without filling gaps', () => {
  const plan = new SpimPlan('x', [task('a', 'profile_major')], {
    planned: () => ({ ...planned, axis_values_um: { y: [20, 40], z: [40] } }),
    footprint: () => frame
  });
  assert.deepEqual(plan.coverage(), {
    x: [[10.5, 17.5]],
    y: [
      [7, 19],
      [27, 39]
    ],
    z: [[42.5, 46.5]]
  });
});

test('taking over an instrument rule keeps its thresholds while changing axes spaces them on the new axis', () => {
  const order = ['right', 'middle', 'left'];
  const rule = { axis: 'x' as const, order, at: [1200, 7900], margin: 100 };
  assert.deepEqual(followAxis('x', rule, order, [0, 9000]), rule);
  assert.deepEqual(followAxis('y', rule, order, [-3000, 6000]), { axis: 'y', order, at: [0, 3000], margin: 100 });
  assert.deepEqual(followAxis('y', 'left', order, [-3000, 6000]), {
    axis: 'y',
    order: ['right', 'left'],
    at: [1500],
    margin: 0
  });
});

test('stage-follow zones change at the boundary while a moving device respects its margin', () => {
  const rule = { axis: 'x' as const, order: ['a', 'b', 'c'], at: [10, 20], margin: 2 };
  assert.equal(followPosition(rule, 10), 'b');
  assert.equal(followPosition(rule, 10, 'a'), 'a');
  assert.equal(followPosition(rule, 12, 'a'), 'b');
  assert.equal(followPosition(rule, 8, 'b'), 'b');
  assert.equal(followPosition(rule, 7, 'b'), 'a');
  assert.equal(followPosition(rule, 20, 'a'), 'c');
});

test('an offset detector stays calibrated when the stage moves, even in a tilted plane', () => {
  const cameras = cameraRectangles([
    {
      right: { x: 1, y: 0, z: 0 },
      down: { x: 0, y: 0.6, z: -0.8 },
      pictures: { left: { corner: [2, -10], width: [8, 0], height: [0, 10] } }
    }
  ]);
  assert.deepEqual(cameras[0].center, [6, -3, 4]);
  assert.deepEqual(footprintsAt(cameras, [10, 20, 30])[0].center, [16, 17, 34]);
  assert.deepEqual(footprintsAt(cameras, [0, 10, 22])[0].center, [6, 7, 26]);
  assert.deepEqual(cameras[0].edges[1], [0, 6, -8]);
  assert.deepEqual(cameras[0].center, [6, -3, 4]);
});

test('a free click moves the two viewing axes through the current stage depth without snapping', () => {
  const stage = [10, 20, 30] as const;
  const clicked = clickedPosition(
    {
      nearestPlane: 'XZ',
      intersectPlane: ([u, v], { center, edges: [a, b] }) => [
        center[0] + u * a[0] + v * b[0],
        center[1] + u * a[1] + v * b[1],
        center[2] + u * a[2] + v * b[2]
      ]
    },
    [2.5, -3],
    stage
  );
  assert.deepEqual(clicked, { x: 12.5, z: 27 });
  assert.deepEqual(stageMove(stage, clicked, [])?.target, [12.5, 20, 27]);
  assert.ok(withinTravel(clicked, { x: [0, 12.5], y: undefined, z: [27, 40] }));
  assert.equal(withinTravel(clicked, { x: [0, 12], y: undefined, z: [27, 40] }), false);
  assert.equal(withinTravel(clicked, { x: [0, 12.5], y: [0, 30], z: undefined }), false);
});

test('capture cells use the full offset field of view and move only the tiled axes within travel', () => {
  const grid = captureGrid(
    'y',
    { x: 10, y: 20, z: 30 },
    { x: [-2, 8], z: [-4, 2] },
    { x: [0, 22], y: undefined, z: [24, 38] }
  );
  assert.ok(grid);
  assert.deepEqual(grid.corner(0, 0), [8, 20, 26]);
  assert.deepEqual(grid.plane.center, [13, 20, 29]);
  assert.deepEqual(grid.cell([17, 20, 31])?.target, { x: 10, z: 30 });
  assert.deepEqual(grid.cell([18, 20, 25])?.target, { x: 20, z: 24 });
  assert.deepEqual(grid.cell([-1, 20, 32])?.target, { x: 0, z: 36 });
  assert.equal(grid.cell([28, 20, 31]), undefined);
  assert.equal(grid.cell([10, 20, 19]), undefined);
});

test('there is no capture grid without a usable tile and both travel ranges', () => {
  const at = { x: 0, y: 0, z: 0 };
  const limits: Record<'x' | 'y' | 'z', [number, number]> = { x: [-10, 10], y: [-10, 10], z: [-10, 10] };
  assert.equal(captureGrid('z', at, { x: [-1, 1] }, limits), undefined);
  assert.equal(captureGrid('z', at, { x: [-1, 1], y: [0, 0] }, limits), undefined);
  assert.equal(captureGrid('x', at, limits, { ...limits, z: undefined }), undefined);
});

test('requested stage axes translate calibrated footprints without recentering or rotating the detector', () => {
  const picture = {
    id: 'left',
    center: [14, 18, 31],
    edges: [
      [0, 3, 4],
      [6, 0, 0]
    ]
  } as const;
  const idle = { x: undefined, y: undefined, z: undefined };
  assert.equal(stageMove([10, 20, 30], idle, [picture]), undefined);
  const move = stageMove([10, 20, 30], { ...idle, x: 0, z: 15 }, [picture]);
  assert.deepEqual(move?.target, [0, 20, 15]);
  assert.deepEqual(move?.footprints[0].center, [4, 18, 16]);
  assert.deepEqual(move?.footprints[0].edges, picture.edges);
  assert.deepEqual(stageMove([10, 12, 30], { ...idle, z: 15 }, [])?.target, [10, 12, 15]);
});

test('the stage arrow follows the projection, clears editing controls and disappears in view', () => {
  assert.equal(stageIndicator([200, 90], 600, 360, []), undefined);
  const right = stageIndicator([900, 180], 600, 360, []);
  assert.ok(right && right.left < 600 && right.left > 550);
  assert.equal(right.angle, 0);
  const shifted = stageIndicator([900, 180], 600, 360, [{ left: 550, top: 175, right: 600, bottom: 185 }]);
  assert.ok(shifted && Math.abs(shifted.top - 180) > 20);
  assert.equal(shifted.angle, Math.atan2(180 - shifted.top, 900 - shifted.left));
});

test('effective dividers retain the owner of each threshold and only constrain neighbors of the same rule', () => {
  const x = { axis: 'x' as const, at: [10, 20], margin: 1, order: ['a', 'b', 'c'] };
  const y = { axis: 'y' as const, at: [12], margin: 2, order: ['a', 'b'] };
  const points = followThresholds(
    { light: x, filter: y, side: 'a', lens: x },
    { filter: 'b', side: y, lens: { ...x, at: [5, 18] } }
  );
  assert.deepEqual(
    points.map((d) => [d.device, d.at, d.overridden]),
    [
      ['light', 10, false],
      ['light', 20, false],
      ['side', 12, true],
      ['lens', 5, true],
      ['lens', 18, true]
    ]
  );
  assert.deepEqual(thresholdRange(x, 0, [3, 30]), [3, 19]);
  assert.deepEqual(thresholdRange(x, 1, [3, 30]), [11, 30]);
});

test('dividers project both axes on a reverse face, preserve physical margins and unstack independently', () => {
  const x = { axis: 'x' as const, at: [10], margin: 2, order: ['a', 'b'] };
  const points = followThresholds({ light: x, lens: x, filter: { ...x, axis: 'y' }, side: { ...x, axis: 'z' } }).map(
    (point) => ({ ...point, id: point.device })
  );
  const view = {
    width: 600,
    height: 400,
    plane: 'XY' as const,
    pose: { center: [0, 0, 0] as const, scale: 5, rotation: [1, 0, 0, 0] as const },
    project: ([x, y]: readonly number[]) => [300 + 5 * x, 200 + 5 * y] as const
  };
  const guides = projectDividers(view, points);
  assert.deepEqual(
    guides.map((g) => [g.divider.id, g.x, g.y, g.stacked, g.band]),
    [
      ['lens', 350, 200, true, 20],
      ['filter', 300, 250, false, 20]
    ]
  );
  assert.equal(guides[1].ny, 1);
  const light = projectDividers(view, [points[0]])[0];
  assert.equal(projectDividers(view, points, [], light)[0].divider.id, 'light');
  points[1].at += 1;
  const dragging = projectDividers(view, points, [], guides[0])[1];
  assert.equal(dragging.grip?.top, guides[0].grip?.top);
  assert.equal(dragging.grip?.left, 355);
  const [a, b] = projectDividers(view, points);
  assert.notEqual(a.grip?.top, b.grip?.top);
  assert.equal(a.grip?.left, 350);
  assert.equal(b.grip?.left, 355);
  assert.deepEqual(projectDividers({ ...view, plane: undefined }, points), []);
  const slices = zoneSlices(points, { x: [0, 10], y: [0, 40], z: [-3, 3] });
  assert.deepEqual(
    slices.map((s) => s.center),
    [
      [10, 20, 0],
      [5, 10, 0]
    ]
  );
  assert.deepEqual(slices[0].edges, [
    [0, 40, 0],
    [0, 0, 6]
  ]);
});

test('task boxes and hulls use the requested points and scan range before there are any tiles', () => {
  const points = [
    { x: 3, y: 5 },
    { x: 11, y: 9 },
    { x: 7, y: 0 },
    { x: 7, y: 4 }
  ];
  const box = taskRegion({ outline: { kind: 'bounding_box', points }, bounds: [-10, 30] }, 'z')!;
  assert.equal(box.segments.length, 12);
  assert.deepEqual(box.segments[0], [
    [3, 0, -10],
    [3, 0, 30]
  ]);
  const hull = taskRegion({ outline: { kind: 'convex_hull', points }, bounds: [-10, 30] }, 'z')!;
  assert.equal(hull.segments.length, 9);
  assert.deepEqual(
    hull.segments.slice(0, 3).map(([low]) => low),
    [
      [3, 5, -10],
      [7, 0, -10],
      [11, 9, -10]
    ]
  );
  const line = taskRegion(
    {
      outline: {
        kind: 'convex_hull',
        points: [
          { x: 1, z: 5 },
          { x: 2, z: 5 },
          { x: 3, z: 5 }
        ]
      },
      bounds: [2, 3]
    },
    'y'
  )!;
  assert.equal(line.segments.length, 4);
  assert.deepEqual(line.segments[1], [
    [3, 2, 5],
    [3, 3, 5]
  ]);
});

test('a single-point box and explicit points span the scan axis without connecting separate captures', () => {
  const points = [
    { y: 2, z: 7 },
    { y: 4, z: 1 }
  ];
  const result = taskRegion({ outline: { kind: 'explicit_points', points }, bounds: [-1, 2] }, 'x')!;
  assert.deepEqual(result.segments, [
    [
      [-1, 2, 7],
      [2, 2, 7]
    ],
    [
      [-1, 4, 1],
      [2, 4, 1]
    ]
  ]);
  assert.deepEqual(
    result.position,
    result.segments.map((segment) => ({ segments: [segment] }))
  );
  const box = taskRegion({ outline: { kind: 'bounding_box', points: points.slice(0, 1) }, bounds: [-1, 2] }, 'x')!;
  assert.deepEqual(box.segments, [result.segments[0]]);
});

test('region grips follow the view and keep a thin scan staggered while its endpoint is dragged', () => {
  const region: Region = {
    outline: {
      kind: 'explicit_points',
      points: [
        { y: 10, z: 20 },
        { y: 30, z: 40 }
      ]
    },
    bounds: [0, 1]
  };
  const task = { region, ...taskRegion(region, 'x')! };
  const view = {
    plane: 'XY' as const,
    pose: { center: [0, 0, 0] as const, scale: 1, rotation: [1, 0, 0, 0] as const },
    project: ([x, y]: readonly number[]) => [-x, y] as const
  };
  const [start, end] = projectGrips(view, task, 'x');
  assert.notEqual(start.at[1], end.at[1]);
  const resized = projectGrips(view, task, 'x', [0, 30]);
  assert.deepEqual(resized[0].at, start.at);
  assert.deepEqual(resized[1].at, [-30, end.at[1]]);
  const face = { ...view, plane: 'YZ' as const, project: ([, y, z]: readonly number[]) => [z, -y] as const };
  assert.deepEqual(
    projectGrips(face, task, 'x').map((g) => g.at),
    [
      [20, -10],
      [40, -30]
    ]
  );
  assert.deepEqual(projectGrips({ ...view, plane: undefined }, task, 'x'), []);
});

test('region drags preserve task order and use the two physical axes, including on an X scan', () => {
  const region: Region = {
    outline: {
      kind: 'explicit_points',
      points: [
        { y: 20, z: 30 },
        { y: 1, z: 3 }
      ]
    },
    bounds: [-1, 5]
  };
  const shape = taskRegion(region, 'x')!;
  const free = { altKey: false, shiftKey: false };
  const translated = editRegion(region, 'x', shape, { kind: 'label' }, { x: -5, y: 0 }, free)!;
  assert.deepEqual(translated.outline.points, [
    { y: 15, z: 30 },
    { y: -4, z: 3 }
  ]);
  const point = { kind: 'point', index: 1 } as const;
  assert.deepEqual(editRegion(region, 'x', shape, point, { x: 4, y: 9 }, free)?.outline.points, [
    { y: 20, z: 30 },
    { y: 5, z: 12 }
  ]);
  assert.equal(editRegion(region, 'x', shape, point, { x: 19, y: 27 }, free), undefined);
  assert.deepEqual(region.outline.points, [
    { y: 20, z: 30 },
    { y: 1, z: 3 }
  ]);
  const start = { kind: 'scan', end: 0 } as const;
  assert.deepEqual(editRegion(region, 'x', shape, start, { x: 1, y: 0 }, { ...free, altKey: true })?.bounds, [0, 4]);
  assert.equal(editRegion(region, 'x', shape, start, { x: 6, y: 0 }, free), undefined);
  assert.equal(editRegion(region, 'x', shape, start, { x: 0, y: 0 }, free), region);
});

test('box resizing anchors the opposite side, combines centre and ratio locks and can grow from a point', () => {
  const region: Region = {
    outline: {
      kind: 'bounding_box',
      points: [
        { x: 0, z: 0 },
        { x: 10, z: 5 }
      ]
    },
    bounds: [0, 1]
  };
  const shape = taskRegion(region, 'y')!;
  const corner = { kind: 'box', x: 1, y: 1 } as const;
  const free = { altKey: false, shiftKey: false };
  const delta = { x: 5, y: 0 };
  assert.deepEqual(editRegion(region, 'y', shape, corner, delta, free)?.outline.points, [
    { x: 0, z: 0 },
    { x: 15, z: 5 }
  ]);
  assert.deepEqual(editRegion(region, 'y', shape, corner, delta, { altKey: true, shiftKey: true })?.outline.points, [
    { x: -4, z: -2 },
    { x: 14, z: 7 }
  ]);
  assert.deepEqual(
    editRegion(region, 'y', shape, { kind: 'box', x: -1, y: 0 }, { x: 2, y: -50 }, free)?.outline.points,
    [
      { x: 2, z: 0 },
      { x: 10, z: 5 }
    ]
  );
  const single: Region = { outline: { kind: 'bounding_box', points: [{ x: 3, z: 1 }] }, bounds: [0, 1] };
  assert.deepEqual(editRegion(single, 'y', taskRegion(single, 'y')!, corner, { x: -2, y: 7 }, free)?.outline.points, [
    { x: 1, z: 1 },
    { x: 3, z: 8 }
  ]);
});

test('a hull edge moves its original endpoints along the normal, exposing an interior point', () => {
  const points = [
    { x: 0, y: 0 },
    { x: 4, y: 0 },
    { x: 2, y: 5 },
    { x: 2, y: 1 }
  ];
  const region: Region = { outline: { kind: 'convex_hull', points }, bounds: [0, 10] };
  const shape = taskRegion(region, 'z')!;
  const edge = { kind: 'edge', from: 0, to: 1 } as const;
  const free = { altKey: false, shiftKey: false };
  assert.equal(shape.ring.length, 3);
  assert.equal(editRegion(region, 'z', shape, edge, { x: 2, y: 0 }, free), region);
  const moved = editRegion(region, 'z', shape, edge, { x: 6, y: 2 }, free)!;
  assert.deepEqual(moved.outline.points, [{ x: 0, y: 2 }, { x: 4, y: 2 }, points[2], points[3]]);
  assert.equal(taskRegion(moved, 'z')!.ring.length, 4);
});

test('coincident profiles share their footprint across nonconsecutive visits without losing identity', () => {
  const plan = new SpimPlan('x', [task('a', 'profile_major')], {
    planned: () => ({
      ...planned,
      scan: {
        ...planned.scan,
        reverse_start_um: { green: 11, red: 11 },
        frames: { green: 3, red: 2 },
        spacing_um: { green: 0.5, red: 1 }
      }
    }),
    footprint: () => frame
  });
  const images = plannedImages(plan);
  assert.deepEqual(
    images.map((image) => image.index),
    [0, 1, 2, 3]
  );
  assert.deepEqual(images[0].visits, [0, 2]);
  assert.deepEqual(images[1].visits, [1, 3]);
  assert.equal(images[2].profiles, 'green + red');
  assert.deepEqual(volumeReadout(plan, images[0]), {
    task: 'a',
    volumes: 'Volumes 0, 2',
    profiles: 'green, red',
    status: undefined
  });
  assert.deepEqual(volumeReadout(plan, images[2]), volumeReadout(plan, images[0]));
  const { color } = volumeColors(images, 'Progress', false, []);
  assert.deepEqual(color(images[0]), color(images[1]));
});

test('missing stage coordinates and profile counts never create a scan at zero or an invented frame', () => {
  for (const source of [
    { ...planned, axis_values_um: {} },
    { ...planned, scan: { ...planned.scan, frames: {} } }
  ]) {
    const plan = new SpimPlan('x', [task('a', 'profile_major')], { planned: () => source, footprint: () => frame });
    assert.equal(plan.volumes.length, 0);
    assert.equal([...plan.path()].length, 0);
  }
});

test('overlaps offer one choice per task but only one move per stage position', () => {
  const plan = new SpimPlan('x', [task('back', 'profile_major'), task('front', 'profile_major')], {
    planned: (id) => ({
      ...planned,
      scan: id === 'front' ? { ...planned.scan, start_um: 50 } : planned.scan,
      zones: [{ devices: {}, cameras: { green: { left: 'a', right: 'offset' }, red: { left: 'a' } } }, planned.zones[1]]
    }),
    footprint: (id) => (id === 'offset' ? { ...frame, origin_um: { ...frame.origin_um, y: 50 } } : frame)
  });
  const images = plannedImages(plan);
  // Each task has five images. Hit both cameras and both profiles at the shared stop,
  // then a second stop belonging only to the back task.
  const hits = [6, 5, 8, 1, 0, 3, 2].map((index) => ({
    layerId: 'planned',
    index,
    itemId: String(images[index].index),
    position: images[index].center,
    depth: 0
  }));
  assert.deepEqual(taskChoices(images, hits.slice(0, 3)), [images[6]]);
  assert.deepEqual(taskChoices(images, hits), [images[6], images[1]]);
  const stops = volumeDestinations(plan, images, hits);
  assert.deepEqual(
    stops.map(({ image, point }) => [image.index, point]),
    [
      [4, { y: 30, z: 40 }],
      [1, { y: 20, z: 40 }]
    ]
  );
  assert.deepEqual(stageMove([99, 0, 0], stops[0].point, [])?.target, [99, 30, 40]);
  assert.deepEqual(volumeDestinations(plan, images, [{ ...hits[0], itemId: '9' }]), []);
});

test('hover reports only the profiles sharing the camera footprint, in acquisition order', () => {
  const plan = new SpimPlan('x', [{ ...task('block', 'position_major'), profiles: ['red', 'green'] }], {
    planned: () => ({
      ...planned,
      scan: { ...planned.scan, reverse_start_um: { green: 10, red: 10 }, frames: { green: 1, red: 1 } },
      zones: [{ devices: {}, cameras: { red: { left: 'a', right: 'offset' }, green: { left: 'a' } } }, planned.zones[1]]
    }),
    footprint: (id) => (id === 'offset' ? { ...frame, origin_um: { ...frame.origin_um, y: 50 } } : frame)
  });
  const [shared, offset] = plannedImages(plan);
  assert.equal(shared.index, offset.index);
  assert.deepEqual(volumeReadout(plan, shared), {
    task: 'block',
    volumes: 'Volumes 0–1',
    profiles: 'red, green',
    status: undefined
  });
  assert.deepEqual(volumeReadout(plan, offset), {
    task: 'block',
    volumes: 'Volume 0',
    profiles: 'red',
    status: undefined
  });
});

test('different stacks at the same stop keep separate progress and share the resolved zone across tasks', () => {
  const plan = new SpimPlan('x', [task('a', 'position_major'), task('b', 'position_major')], {
    planned: (id) => (id === 'a' ? planned : { ...planned, zones: [...planned.zones].reverse() }),
    footprint: () => frame
  });
  const images = plannedImages(plan);
  const [green, red, next, , secondTask] = images;
  assert.deepEqual(green.visits, [0]);
  assert.deepEqual(red.visits, [1]);
  const slots = new Map<string, number>();
  const zones = (items: typeof images) => volumeColors(items, 'Zone', false, ['#112233', '#334455'], slots);
  const { color } = zones(images);
  assert.deepEqual(color(green), color(red));
  assert.notDeepEqual(color(green), color(secondTask));
  assert.deepEqual(color(next), color(secondTask));
  assert.deepEqual(zones([next]).color(next), color(next));
  const profile = volumeColors(images, 'Profile', false, []);
  assert.notDeepEqual(profile.color(green), profile.color(red));
  assert.deepEqual(profile.color(green), profile.color(secondTask));
  const byTask = volumeColors(images, 'Task', false, []);
  assert.deepEqual(byTask.color(green), byTask.color(next));
  assert.notDeepEqual(byTask.color(green), byTask.color(secondTask));
});
