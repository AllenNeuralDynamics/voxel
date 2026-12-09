import { fileURLToPath } from 'node:url';

import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite-plus';

import { kitIcons } from '@voxel/kit/vite';

import { docsPages } from './vite/docs-pages';

/** `exports` in the kit's package.json blocks deep imports by name, but a relative path skips it. */
const VIA_KIT = { regex: '^(\\.\\./)+kit(/|$)', message: 'Import the kit through @voxel/kit.' };

export default defineConfig({
  plugins: [docsPages(), tailwindcss(), kitIcons(), sveltekit()],
  // Its own ports, so it runs next to the station app (5273).
  // The written docs live in the repository's `docs/`, outside this app.
  server: {
    port: 4539,
    watch: process.env.CHOKIDAR_USEPOLLING === '1' ? { usePolling: true } : undefined,
    fs: { allow: [fileURLToPath(new URL('../..', import.meta.url))] }
  },
  preview: { port: 3428 },
  lint: {
    ignorePatterns: ['static/**'],
    rules: {
      'no-restricted-imports': ['error', { patterns: [VIA_KIT] }]
    }
  }
});
