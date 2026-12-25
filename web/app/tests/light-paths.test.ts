import assert from 'node:assert/strict';
import { test } from 'node:test';

import { LightPaths } from '../src/lib/models/instrument/light-paths.ts';

const paths = new LightPaths({
  laser: { to: 'selector' },
  selector: { to: { left: 'left', right: 'right' } },
  left: { to: 'specimen' },
  right: { to: 'specimen' },
  specimen: { to: 'objective' },
  objective: { to: ['camera', 'other'] },
  camera: { width: { x: 1 }, height: { y: 1 } },
  other: { width: { x: 1 }, height: { y: 1 } }
});

const channels = { gfp: { camera: 'laser' } };

test('a profile follows its selected router position and only its own camera', () => {
  const [channel] = paths.channels({ channels, positions: { selector: 'left' } });
  assert.deepEqual(
    channel.paths.map((one) => one.nodes.join('>')),
    ['laser>selector>left>specimen', 'specimen>objective>camera']
  );
});

test('a profile that leaves the router unset keeps both excitation paths', () => {
  const [channel] = paths.channels({ channels, positions: {} });
  assert.deepEqual(
    channel.paths.map((one) => one.nodes.join('>')),
    ['laser>selector>left>specimen', 'laser>selector>right>specimen', 'specimen>objective>camera']
  );
});
