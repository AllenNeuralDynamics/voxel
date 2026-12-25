import { execFileSync } from 'node:child_process';

import { createClient } from '@hey-api/openapi-ts';

// Read the mounted HTTP contracts without starting a Station or opening a database.
const schema = execFileSync(
  'uv',
  [
    'run',
    '--no-sync',
    'python',
    '-c',
    `
import json
from vxl_app.server.app import api_schema
print(json.dumps(api_schema()))
`
  ],
  { cwd: '../..', encoding: 'utf8' }
);

await createClient({
  input: JSON.parse(schema),
  output: 'src/lib/api/generated',
  plugins: [
    { name: '@hey-api/typescript', enums: 'javascript' },
    { name: '@hey-api/client-fetch', baseUrl: false, throwOnError: true },
    {
      name: '@hey-api/sdk',
      responseStyle: 'data',
      operations: { strategy: 'single', containerName: 'VoxelSdk' }
    },
    { name: '@tanstack/svelte-query' }
  ]
});
