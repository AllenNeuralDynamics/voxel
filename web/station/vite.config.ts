import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite-plus';

import { kitIcons } from '@voxel/kit/vite';

/** `exports` in the kit's package.json blocks deep imports by name, but a relative path skips it. */
const VIA_KIT = { regex: '^(\\.\\./)+kit(/|$)', message: 'Import the kit through @voxel/kit.' };

export default defineConfig({
  plugins: [tailwindcss(), kitIcons(), sveltekit()],
  // In dev, the station's server answers the data paths; `vxl station start` runs it on port 8000.
  server: { proxy: { '/api': { target: 'http://localhost:8000', ws: true } } },
  lint: {
    ignorePatterns: ['static/**'],
    rules: {
      'no-restricted-imports': ['error', { patterns: [VIA_KIT] }]
    },
    // The layers, lowest first: core (business logic), ui (what the screen shares), features, shell. A layer imports
    // only the layers below it. An override replaces the base rule, so each one repeats VIA_KIT.
    overrides: [
      {
        files: ['src/lib/core/**'],
        rules: {
          'no-restricted-imports': [
            'error',
            {
              patterns: [
                VIA_KIT,
                {
                  group: ['$lib/ui', '$lib/ui/**', '$lib/features', '$lib/features/**', '$lib/shell', '$lib/shell/**'],
                  message: 'Core imports only core.'
                },
                { regex: '^(\\.\\./)+(ui|features|shell)(/|$)', message: 'Core imports only core.' }
              ]
            }
          ]
        }
      },
      {
        files: ['src/lib/ui/**'],
        rules: {
          'no-restricted-imports': [
            'error',
            {
              patterns: [
                VIA_KIT,
                {
                  group: ['$lib/features', '$lib/features/**', '$lib/shell', '$lib/shell/**'],
                  message: 'The ui layer imports only core and ui.'
                }
              ]
            }
          ]
        }
      },
      {
        files: ['src/lib/features/**'],
        rules: {
          'no-restricted-imports': [
            'error',
            {
              patterns: [VIA_KIT, { group: ['$lib/shell', '$lib/shell/**'], message: 'Features do not import shell.' }]
            }
          ]
        }
      }
    ]
  }
});
