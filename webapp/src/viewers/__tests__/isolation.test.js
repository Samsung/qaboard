/**
 * The benchmark, flame graph, parallel coordinates, audio, transcript, recording, events and CSV viewers are standalone components, like the image viewer
 * (src/image-viewer/): they import only third-party packages and their own files, the app reaches them only through
 * their adapter, they are loaded lazily, and their styles don't leak to the rest of the page.
 * Run with: cd webapp && npm test -- isolation
 */
import { readdirSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { cwd } from 'node:process';
import { describe, expect, it } from 'vitest';

// vitest runs in webapp/, and gives CSS files empty with ?raw
const stylesheets = folder => {
  const dir = resolve(cwd(), 'src/viewers', folder);
  return Object.fromEntries(readdirSync(dir).filter(f => f.endsWith('.css')).map(f => [f, readFileSync(resolve(dir, f), 'utf-8')]));
};

// what a file imports, statically or dynamically
const imports = source => [
  ...source.matchAll(/^\s*import\s[^'"]*?\sfrom\s+['"]([^'"]+)['"]/gm),
  ...source.matchAll(/^\s*import\s+['"]([^'"]+)['"]/gm),
  ...source.matchAll(/\bimport\(\s*['"]([^'"]+)['"]/g),
  ...source.matchAll(/^\s*export\s[^'"]*?\sfrom\s+['"]([^'"]+)['"]/gm),
].map(m => m[1]);

// The playgrounds (playground.jsx) are development pages, outside the build: they may use the app's CSS.
// - adapter: the only file of the app that imports from the viewer's folder (but `shared`: files of the viewer's whose
//   hooks the app reuses, from code it loads lazily),
// - lazy: where the viewer's code is split from the app's: the file that has the dynamic import(), and what it imports.
//   OutputViewer.jsx loads the adapters of the viewers of output files; an adapter can also load its viewer itself.
// - uses: the folders of other standalone viewers it imports from, hosts: the viewers of the app that use it, instead of an adapter.
const viewers = {
  benchmarks: {
    sources: import.meta.glob(['../benchmarks/*.{js,jsx}', '!../benchmarks/playground.jsx'], { query: '?raw', import: 'default', eager: true }),
    css: stylesheets('benchmarks'),
    packages: ['react', '@blueprintjs/core', '@tanstack/react-virtual'],
    prefixes: ['qa-bench'],
    adapter: '../benchmarks-viewer.jsx',
    lazy: { file: '../OutputViewer.jsx', specifier: './benchmarks-viewer' },
  },
  flamegraph: {
    sources: import.meta.glob(['../flamegraph/*.{js,jsx}', '!../flamegraph/playground.jsx'], { query: '?raw', import: 'default', eager: true }),
    css: stylesheets('flamegraph'),
    packages: ['react', '@blueprintjs/core', 'd3-selection', 'd3-flame-graph'],
    // d3-flame-graph's own classes are only styled under .flame-graph
    prefixes: ['qa-flame', 'flame-graph'],
    adapter: '../flame-graph.jsx',
    lazy: { file: '../OutputViewer.jsx', specifier: './flame-graph' },
  },
  audio: {
    sources: import.meta.glob(['../audio/*.{js,jsx}', '!../audio/playground.jsx'], { query: '?raw', import: 'default', eager: true }),
    css: stylesheets('audio'),
    packages: ['react', '@blueprintjs/core'],
    prefixes: ['qa-audio'],
    // the track of the regions people mark
    uses: ['timeline'],
    adapter: '../audio-viewer.jsx',
    // useWidth: the logged media (media/) and series plots measure themselves with it
    shared: ['audio/hooks'],
    lazy: { file: '../OutputViewer.jsx', specifier: './audio-viewer' },
  },
  // part of the audio and video viewers, that load it: no adapter
  timeline: {
    sources: import.meta.glob(['../timeline/*.{js,jsx}', '!../timeline/{playground,demo}.jsx'], { query: '?raw', import: 'default', eager: true }),
    css: stylesheets('timeline'),
    packages: ['react'],
    prefixes: ['qa-timeline'],
    hosts: ['../videos/'],
  },
  transcript: {
    sources: import.meta.glob(['../transcript/*.{js,jsx}', '!../transcript/playground.jsx'], { query: '?raw', import: 'default', eager: true }),
    css: stylesheets('transcript'),
    packages: ['react', '@blueprintjs/core'],
    prefixes: ['qa-transcript'],
    adapter: '../transcript-viewer.jsx',
    lazy: { file: '../OutputViewer.jsx', specifier: './transcript-viewer' },
  },
  rerun: {
    sources: import.meta.glob(['../rerun/*.{js,jsx}', '!../rerun/playground.jsx'], { query: '?raw', import: 'default', eager: true }),
    css: stylesheets('rerun'),
    // the Rerun viewer itself is loaded with import() when the viewer is first on screen
    packages: ['react', '@blueprintjs/core', '@rerun-io/web-viewer'],
    prefixes: ['qa-recording'],
    adapter: '../recording-viewer.jsx',
    lazy: { file: '../OutputViewer.jsx', specifier: './recording-viewer' },
  },
  events: {
    sources: import.meta.glob(['../events/*.{js,jsx}', '!../events/playground.jsx'], { query: '?raw', import: 'default', eager: true }),
    css: stylesheets('events'),
    packages: ['react', '@blueprintjs/core'],
    prefixes: ['qa-events'],
    adapter: '../events-viewer.jsx',
    // cards read the files named like events before they show them (useEventFiles.js)
    shared: ['events/events'],
    lazy: { file: '../OutputViewer.jsx', specifier: './events-viewer' },
  },
  csv: {
    sources: import.meta.glob(['../csv/*.{js,jsx}', '!../csv/playground.jsx'], { query: '?raw', import: 'default', eager: true }),
    css: stylesheets('csv'),
    packages: ['react', 'ag-grid-community', 'ag-grid-react'],
    prefixes: ['qa-csv'],
    adapter: '../csv-viewer.jsx',
    lazy: { file: '../OutputViewer.jsx', specifier: './csv-viewer' },
  },
  binary: {
    sources: import.meta.glob(['../binary/*.{js,jsx}', '!../binary/playground.jsx'], { query: '?raw', import: 'default', eager: true }),
    css: stylesheets('binary'),
    packages: ['react', '@blueprintjs/core', '../../image-viewer', '../../image-viewer/colormaps'],
    prefixes: ['qa-binary'],
    adapter: '../binary-viewer.jsx',
    // reads runs' files by ranges (binaryFile.js)
    shared: ['binary/source'],
    lazy: { file: '../OutputViewer.jsx', specifier: './binary-viewer' },
  },
  parallel: {
    sources: import.meta.glob(['../parallel/*.{js,jsx}', '!../parallel/playground.jsx'], { query: '?raw', import: 'default', eager: true }),
    css: stylesheets('parallel'),
    packages: ['react', '@blueprintjs/core'],
    prefixes: ['qa-parallel'],
    // the plot of Tuning analysis: its adapter loads it when a report shows it
    adapter: '../../components/tuning/ParallelCoordinatesPlot.jsx',
    lazy: { file: '../../components/tuning/ParallelCoordinatesPlot.jsx', specifier: '../../viewers/parallel/ParallelCoordinates' },
  },
};

// Everything else in the app, but the viewers' own folders and the tests
const app = import.meta.glob(['../../**/*.{js,jsx}', '!../../**/__tests__/**', '!../../**/*.test.{js,jsx}', '!../benchmarks/**', '!../flamegraph/**', '!../parallel/**', '!../audio/**', '!../timeline/**', '!../transcript/**', '!../rerun/**', '!../csv/**', '!../events/**'], { query: '?raw', import: 'default', eager: true });

describe.each(Object.entries(viewers))('the %s viewer', (folder, { sources, css, packages, prefixes, adapter, lazy, shared = [], uses = [], hosts = [] }) => {
  const own = new RegExp(`^\\./[\\w.-]+$${uses.map(other => `|^\\.\\./${other}/[\\w.-]+$`).join('')}`);
  it("imports nothing from the app", () => {
    expect(Object.keys(sources).length).toBeGreaterThan(1);
    for (const [file, source] of Object.entries(sources))
      for (const specifier of imports(source))
        expect([file, specifier]).toEqual([file, expect.toSatisfy(s => own.test(s) || packages.includes(s))]);
  });

  it('is reached by the app only through its adapter, loaded lazily', () => {
    for (const [file, source] of Object.entries(app)) {
      const inside = imports(source).filter(s => s.includes(`${folder}/`) && !shared.some(file => s.endsWith(file)));
      // ... and by the app of `qa mcp` (src/mcp-app/), another host of the viewers, built apart
      if (file === adapter || file.startsWith('../../mcp-app/') || hosts.some(host => file.startsWith(host))) continue;
      expect([file, inside]).toEqual([file, []]);
    }
    if (!adapter) return;
    expect(app[adapter]).toBeDefined();
    // split from the app's code: imported with import(), and not statically, where the viewer says it is
    const loader = app[lazy.file];
    const specifier = lazy.specifier.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    expect(loader).toMatch(new RegExp(`\\bimport\\(\\s*['"]${specifier}['"]`));
    expect(loader).not.toMatch(new RegExp(`^\\s*import\\s[^'"]*['"]${specifier}['"]`, 'm'));
    // ... and what it loads is the adapter, or the viewer from its adapter
    const loaded = lazy.file === adapter ? lazy.specifier.includes(`${folder}/`) : lazy.specifier.replace(/^\.\//, '../') === adapter.replace(/\.jsx$/, '');
    expect([lazy.file, lazy.specifier, loaded]).toEqual([lazy.file, lazy.specifier, true]);
  });

  it("styles only its own elements", () => {
    expect(Object.keys(css).length).toBeGreaterThan(0);
    for (const [file, source] of Object.entries(css)) {
      expect(source.length).toBeGreaterThan(100);
      const rules = source.replace(/\/\*[\s\S]*?\*\//g, '').replace(/@(container|media)[^{]*\{/g, '').match(/[^{}]+(?=\{)/g) ?? [];
      for (const selectors of rules) {
        for (const selector of selectors.split(',').map(s => s.trim()).filter(Boolean)) {
          // a dark theme ancestor is fine; the selector must then be about the viewer's classes
          const own = selector.replace(/^\.bp6-dark\s+/, '');
          expect([file, selector]).toEqual([file, expect.toSatisfy(() => prefixes.some(p => own.startsWith(`.${p}`)))]);
        }
      }
    }
  });
});
