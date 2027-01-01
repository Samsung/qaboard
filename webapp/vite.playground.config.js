// The viewers on their own, with generated data and no server: the docs site shows them in its pages ("Try it here",
// website/src/components/Playground). `npm run build:playground` writes build-playground/, which the website's build
// copies when it's there (website/plugins/playground).
// The pages are the viewers' playgrounds, those of their development (npm start, then /<name>.html). To show another
// in the docs, add it to website/src/components/Playground/playgrounds.json.
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react, { reactCompilerPreset } from '@vitejs/plugin-react';
import babel from '@rolldown/plugin-babel';
import { blueprintIcons } from './blueprintIcons.js';

const src = fileURLToPath(new URL('./src/', import.meta.url));
const schemas = fileURLToPath(new URL('../qaboard/schemas', import.meta.url));

// The pages the docs show, and what they say of each
const playgrounds = JSON.parse(readFileSync(new URL('../website/src/components/Playground/playgrounds.json', import.meta.url), 'utf8'));
const PAGES = [...new Set(playgrounds.map(({ page }) => page))];

// What only helps the viewers' development isn't shown in the docs: elements with data-dev
const withoutDevParts = () => ({
  name: 'qaboard-playground-without-dev-parts',
  transformIndexHtml: () => [
    { tag: 'style', children: 'body { margin: 0; } [data-dev], :has(> input[data-dev]) { display: none !important; }' },
    // search engines send people to the docs' pages, not to a viewer without its explanations
    { tag: 'meta', attrs: { name: 'robots', content: 'noindex' } },
  ],
});

// Megabytes that no page opens: the editor of the runs' local changes, which the metrics' tables link to
const withoutEditor = () => ({
  name: 'qaboard-playground-without-editor',
  enforce: 'pre',
  load: id => (/src\/components\/MonacoEditorImpl\.jsx$/.test(id.replaceAll('\\', '/')) ? 'export default () => null' : null),
});

export default defineConfig({
  plugins: [
    react(),
    babel({ presets: [reactCompilerPreset()] }),
    blueprintIcons({ include: id => id.startsWith(src) && /\.[jt]sx?$/.test(id), fallback: false }),
    withoutDevParts(),
    withoutEditor(),
  ],
  resolve: { alias: [{ find: 'qaboard-schemas', replacement: schemas }] },
  define: {
    'import.meta.env.QABOARD_RELEASE': '""',
    'import.meta.env.QABOARD_RELEASE_NOTES_POPUP': 'false',
  },
  // Relative: the docs are under /qaboard/ on the public site, /docs/ in a server's web app
  base: './',
  // the web app's favicons and manifest
  publicDir: false,
  build: {
    // the docs' build copies what's in build-playground/ at its root
    outDir: 'build-playground/playground',
    emptyOutDir: true,
    // the playgrounds await their data at the top level
    target: 'esnext',
    // plotly is big, and only loaded by the pages that show it
    chunkSizeWarningLimit: 5000,
    rollupOptions: {
      input: Object.fromEntries(PAGES.map(name => [name, fileURLToPath(new URL(`./${name}.html`, import.meta.url))])),
      output: {
        codeSplitting: {
          groups: [
            { name: 'blueprint-icons', test: /^\0virtual:blueprint-icon\// },
          ],
        },
      },
    },
  },
  worker: { format: 'es' },
});
