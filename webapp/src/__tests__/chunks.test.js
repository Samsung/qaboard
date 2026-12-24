// The files the first load comes in (webapp/chunks.js)
import { fileBrowserApart, firstLoad } from '../../chunks.js';

test('the web app and the file browser share files, not those that start them', () => {
  const lib = name => `/qa/node_modules/${name}/index.js`;
  const graph = {
    '/qa/index.html': { importedIds: ['/qa/src/index.jsx'] },
    '/qa/src/index.jsx': { importedIds: [lib('router'), lib('react'), '/qa/src/theme.js', '/qa/src/plot.js'], dynamicallyImportedIds: ['/qa/src/Page.jsx'] },
    '/qa/files.html': { importedIds: ['/qa/src/files/index.jsx'] },
    '/qa/src/files/index.jsx': { importedIds: [lib('react'), '/qa/src/theme.js'], dynamicallyImportedIds: ['/qa/src/Viewer.jsx'] },
    '/qa/src/Viewer.jsx': { importedIds: ['/qa/src/plot.js', lib('yaml')] },
  };
  // the bundler's getModuleInfo needs its `this`
  const context = { graph, getModuleInfo(id) { return this.graph[id] ?? null; } };
  const groups = firstLoad({ app: '/qa/index.html', file_browser: '/qa/files.html' });
  // at most one group takes each module
  const name = id => {
    const names = groups.map(group => group.name(id, context)).filter(n => n !== null);
    expect(names.length).toBeLessThan(2);
    return names[0] ?? null;
  };
  const chunks = ids => Object.fromEntries(ids.map(id => [id, name(id)]));
  expect(chunks(['/qa/src/index.jsx', '/qa/src/theme.js', '/qa/src/plot.js', lib('router'), lib('react'), lib('yaml'), '/qa/src/files/index.jsx'])).toEqual({
    '/qa/src/index.jsx': 'main',
    '/qa/src/theme.js': 'shared-files',
    '/qa/src/plot.js': 'shared-viewers',
    [lib('router')]: 'vendor',
    [lib('react')]: 'vendor-files',
    // the file browser's own
    [lib('yaml')]: null,
    '/qa/src/files/index.jsx': null,
  });
});

test('the build fails when it would', () => {
  const chunk = (moduleIds, imports = [], dynamicImports = []) => ({ type: 'chunk', moduleIds, imports, dynamicImports });
  const build = (viewer_imports, app_imports = []) => {
    const bundle = {
      'app.js': chunk(['/qa/webapp/src/index.jsx'], app_imports),
      'files.js': chunk(['/qa/webapp/src/files/index.jsx'], ['vendor.js'], ['viewer.js']),
      'viewer.js': chunk(['/qa/webapp/src/Viewer.jsx'], viewer_imports),
      'vendor.js': chunk([]),
    };
    for (const [fileName, file] of Object.entries(bundle)) file.fileName = fileName;
    fileBrowserApart().generateBundle.call({ error: message => { throw new Error(message); } }, {}, bundle);
  };
  expect(() => build(['vendor.js'])).not.toThrow();
  expect(() => build(['app.js'])).toThrow('files.html loads app.js');
  expect(() => build([], ['files.js'])).toThrow('index.html loads files.js');
});
