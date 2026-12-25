import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite-plus';

import { kitIcons } from '@voxel/kit/vite';

/** `exports` in the kit's package.json blocks deep imports by name, but a relative path skips it. */
const VIA_KIT = { regex: '^(\\.\\./)+kit(/|$)', message: 'Import the kit through @voxel/kit.' };
const NO_ROUTES = { regex: '^(?:\\.\\./)+(?:src/)?routes/', message: 'Keep page dependencies in routes.' };

// Check both $lib and relative paths. Models can use Svelte reactivity without a component tree.
const LIB = '^(?:\\$lib/|(?:\\.\\./)+(?:lib/)?)';
const NO_MODELS = { regex: LIB + 'models/', message: 'The API supplies data to models.' };
const DATA_IMPORTS = {
  paths: [
    {
      name: 'svelte',
      importNames: ['createContext', 'getContext', 'getAllContexts', 'setContext', 'hasContext'],
      message: 'Provide and read component contexts in ui or routes.'
    },
    {
      name: '@voxel/kit/failures',
      importNames: ['handleFailures', 'reportFailure'],
      message: 'Report failures in ui or routes.'
    }
  ],
  patterns: [
    VIA_KIT,
    NO_ROUTES,
    { regex: LIB + 'ui/', message: 'Keep presentation logic in ui or routes.' },
    { group: ['$app/**'], message: 'Keep navigation in ui or routes.' },
    {
      regex: '^@voxel/kit(?:$|/(?:cn|colors|format|icons|pane|style)\\b)',
      message: 'Use kit components and formatting in ui or routes.'
    }
  ]
};

export default defineConfig({
  plugins: [tailwindcss(), kitIcons(), sveltekit()],
  // In dev, the station's server answers the data paths; `vxl start` runs it on port 8000.
  server: { proxy: { '/api': { target: 'http://localhost:8000', ws: true } } },
  lint: {
    ignorePatterns: ['static/**'],
    rules: {
      'no-restricted-imports': ['error', { patterns: [VIA_KIT] }]
    },
    overrides: [
      {
        files: ['src/lib/api/**'],
        rules: {
          'no-restricted-imports': ['error', { ...DATA_IMPORTS, patterns: [...DATA_IMPORTS.patterns, NO_MODELS] }]
        }
      },
      {
        files: ['src/lib/models/**'],
        rules: { 'no-restricted-imports': ['error', DATA_IMPORTS] }
      },
      {
        files: ['src/lib/ui/**'],
        rules: { 'no-restricted-imports': ['error', { patterns: [VIA_KIT, NO_ROUTES] }] }
      }
    ]
  }
});
