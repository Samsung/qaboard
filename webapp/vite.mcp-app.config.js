// Builds the app of `qa mcp` (src/mcp-app/) as one HTML file, build/mcp-app.html: npm run build:mcp-app, which
// `npm run build` runs after the web app's. QA-Board serves it next to the web app, and `qa mcp` gets it from there
// (fetch_app in qaboard/mcp_server.py): the Python package has no build of its own.
// MCP hosts render it in a sandboxed iframe without network access, and QA-Board runs in networks without internet:
// the scripts and styles are in the file.
import { existsSync, readFileSync } from 'node:fs';
import { dirname, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { blueprintIcons } from './blueprintIcons.js';

const root = dirname(fileURLToPath(import.meta.url));
const source = 'src/mcp-app';
// The standalone viewers the app shows (src/mcp-app/Rich.jsx)
const viewers = ['benchmarks', 'flamegraph', 'junit', 'transcript'].map(folder => `src/viewers/${folder}`);

// The icons its files name come with them, nothing loads the others (blueprintIcons.js)
const icons = () => blueprintIcons({ include: id => id.startsWith(resolve(root, 'src')) && /\.jsx?$/.test(id), fallback: false });

// What the app is made of: its own files, the image viewer and the standalone viewers. A file of the web app (its API, its pages)
// doesn't belong in a page that runs in a chat, and would bring megabytes
const allowed = new RegExp(`^(${[source, 'src/image-viewer', ...viewers].join('|')})/[\\w.-]+$|^src/(viewers/fileTypes|utils/lineDiff)\\.js$`);
// Hosts load the file for every answer it shows
const MAX_BYTES = 2_000_000;

// One file: the script and the styles in the page
const singleFile = () => ({
  name: 'qaboard-mcp-app-single-file',
  // after Vite wrote the stylesheet
  enforce: 'post',
  generateBundle(_, bundle) {
    const files = [...this.getModuleIds()].map(id => id.split('?')[0])
      .filter(id => id.startsWith(resolve(root, 'src')) && existsSync(id)).map(id => relative(root, id).replaceAll('\\', '/'));
    const others = [...new Set(files)].filter(file => !allowed.test(file));
    if (others.length) this.error(`The app of qa mcp bundles files of the web app: ${others.join(', ')}. It can only import its own files and the standalone viewers.`);
    let script = '', style = '';
    for (const [name, output] of Object.entries(bundle)) {
      if (output.type === 'chunk') script += output.code;
      else if (name.endsWith('.css')) style += output.source;
      delete bundle[name];
    }
    // the page's parser must not see the end of the elements in their content
    const html = readFileSync(resolve(root, source, 'page.html'), 'utf-8')
      .replace('/*styles*/', () => style.replace(/<\/style/gi, '<\\/style'))
      .replace('/*script*/', () => script.replace(/<\/script/gi, '<\\/script').replace(/<!--/g, '<\\!--'));
    if (html.length > MAX_BYTES) this.error(`The app of qa mcp is ${html.length} bytes, more than ${MAX_BYTES}: what got in?`);
    if (/<script[^>]+src=|<link[^>]+href=|@import|url\(\s*["']?https?:/.test(html)) this.error('The app of qa mcp must load nothing: hosts give it no network.');
    this.emitFile({ type: 'asset', fileName: 'mcp-app.html', source: html });
  },
});

export default defineConfig({
  plugins: [icons(), react(), singleFile()],
  publicDir: false,
  // one script, not a module: nothing is loaded by URL (Vite's helper for import() asks for it)
  define: { 'import.meta.url': '""', 'import.meta.resolve': 'undefined' },
  build: {
    // with the web app's build, that nginx serves
    outDir: 'build',
    emptyOutDir: false,
    sourcemap: false,
    cssCodeSplit: false,
    modulePreload: false,
    // fonts and images, if a dependency brings some: in the file too
    assetsInlineLimit: Infinity,
    rollupOptions: {
      input: `${source}/main.jsx`,
      output: { format: 'iife', codeSplitting: false },
    },
  },
});
