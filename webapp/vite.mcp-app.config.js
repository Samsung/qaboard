// Builds the app of `qa mcp` (src/mcp-app/) as one HTML file, qaboard/mcp_app.html: npm run build:mcp-app
// MCP hosts render it in a sandboxed iframe without network access, and QA-Board runs in networks without internet:
// the scripts and styles are in the file. It is committed (pip installs of the repository and the backend's image
// have no npm): src/mcp-app/__tests__/built.test.js fails when it's older than its sources.
import { createHash } from 'node:crypto';
import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { dirname, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const root = dirname(fileURLToPath(import.meta.url));
const source = 'src/mcp-app';
// The standalone viewers the app shows (src/mcp-app/Rich.jsx)
const viewers = ['benchmarks', 'flamegraph', 'junit', 'transcript'].map(folder => `src/viewers/${folder}`);

// Blueprint loads icons' paths when they are first shown, all of them in one chunk (1 MB): here, only those whose
// names the app's sources mention, in place of its loaders
const icons_id = '\0qaboard-mcp-app-icons';
const icon_paths = size => resolve(root, `node_modules/@blueprintjs/icons/lib/esm/generated/${size}px/paths`);
const icons = () => ({
  name: 'qaboard-mcp-app-icons',
  enforce: 'pre',
  resolveId(id, importer) {
    if (/paths-loaders\/(splitPathsBySize|allPaths)Loader$/.test(id) && importer?.includes('@blueprintjs/icons')) return icons_id;
  },
  load(id) {
    if (id !== icons_id) return;
    const names = new Set();
    for (const folder of [source, ...viewers])
      for (const file of readdirSync(resolve(root, folder)).filter(f => /\.jsx?$/.test(f)))
        for (const [, name] of readFileSync(resolve(root, folder, file), 'utf-8').matchAll(/['"]([a-z0-9]+(?:-[a-z0-9]+)*)['"]/g))
          if (name !== 'index' && existsSync(resolve(icon_paths(16), `${name}.js`))) names.add(name);
    const sorted = [...names].sort();
    const imports = sorted.flatMap((name, i) => [16, 20].map(size => `import p${size}_${i} from ${JSON.stringify(resolve(icon_paths(size), `${name}.js`))};`));
    const record = size => `{ ${sorted.map((name, i) => `${JSON.stringify(name)}: p${size}_${i}`).join(', ')} }`;
    return `${imports.join('\n')}
const paths = { 16: ${record(16)}, 20: ${record(20)} };
export const splitPathsBySizeLoader = async (name, size) => paths[size < 20 ? 16 : 20][name];
export const allPathsLoader = splitPathsBySizeLoader;`;
  },
});

// One file: the script and the styles in the page. `sources` says what it was built from, for built.test.js
const singleFile = () => ({
  name: 'qaboard-mcp-app-single-file',
  // after Vite wrote the stylesheet
  enforce: 'post',
  generateBundle(_, bundle) {
    const files = [...this.getModuleIds()].map(id => id.split('?')[0])
      .filter(id => id.startsWith(resolve(root, 'src')) && existsSync(id)).map(id => relative(root, id).replaceAll('\\', '/'));
    const unique = [...new Set(files)].sort();
    const hash = createHash('sha256');
    for (const file of unique) hash.update(file).update('\0').update(readFileSync(resolve(root, file))).update('\0');
    let script = '', style = '';
    for (const [name, output] of Object.entries(bundle)) {
      if (output.type === 'chunk') script += output.code;
      else if (name.endsWith('.css')) style += output.source;
      delete bundle[name];
    }
    // the page's parser must not see the end of the elements in their content
    const html = readFileSync(resolve(root, source, 'page.html'), 'utf-8')
      .replace('/*styles*/', () => style.replace(/<\/style/gi, '<\\/style'))
      .replace('/*script*/', () => script.replace(/<\/script/gi, '<\\/script').replace(/<!--/g, '<\\!--'))
      .replace('/*sources*/', () => JSON.stringify({ hash: hash.digest('hex'), files: unique }).replace(/</g, '\\u003c'));
    this.emitFile({ type: 'asset', fileName: 'mcp_app.html', source: html });
  },
});

export default defineConfig({
  plugins: [icons(), react(), singleFile()],
  publicDir: false,
  // one script, not a module: nothing is loaded by URL (Vite's helper for import() asks for it)
  define: { 'import.meta.url': '""', 'import.meta.resolve': 'undefined' },
  build: {
    // next to mcp_server.py, which serves it
    outDir: '../qaboard',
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
