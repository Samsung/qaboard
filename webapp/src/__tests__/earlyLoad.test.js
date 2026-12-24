// What index.html asks for before the app runs (webapp/earlyLoad.js)
import { QueryClient } from '@tanstack/react-query';
import { earlyLoad, load_early, page_files } from '../../earlyLoad.js';
import { commitQuery } from '../api/queries';

const files = { commits: ['/assets/list.js'], commit: ['/assets/commit.js', '/assets/commit.css'] };
const hints = url => {
  document.head.replaceChildren();
  const { pathname, search } = new URL(url, 'http://qa');
  load_early(files, { pathname, search });
  return [...document.head.querySelectorAll('link')].map(link => ({ rel: link.rel, as: link.getAttribute('as') ?? link.as, href: link.getAttribute('href') }));
};
const requests = url => hints(url).filter(hint => hint.as === 'fetch').map(hint => hint.href);
afterEach(() => document.head.replaceChildren());

describe('index.html asks early for', () => {
  test("the page's files", () => {
    expect(hints('/group/repo/commits').map(h => h.href)).toEqual(['/assets/list.js']);
    expect(hints('/group/repo/commits/feat/x').map(h => h.href)).toEqual(['/assets/list.js']);
    expect(hints('/group/repo/commit').map(h => h.href)).toEqual(['/assets/commit.js', '/assets/commit.css']);
  });

  test('nothing on the other pages', () => {
    for (const url of ['/', '/projects', '/group/repo', '/group/repo/inputs', '/settings/tokens', '/group/commits-tool'])
      expect(hints(url)).toEqual([]);
  });

  // else browsers download them twice: thousands of runs, for big commits
  test('the commits compared, by exactly the URL the app asks', async () => {
    const asked = [];
    vi.stubGlobal('fetch', vi.fn(async (url, { method, credentials, headers }) => {
      asked.push(url);
      // what <link rel="preload" as="fetch" crossorigin="anonymous"> sends
      expect({ method, credentials, headers }).toEqual({ method: 'GET', credentials: 'same-origin', headers: {} });
      return new Response('{"batches": {}}');
    }));
    try {
      const client = new QueryClient();
      for (const project of ['group/repo', 'a b/c+d (é)']) {
        asked.length = 0;
        for (const id of ['0a1b2c3', 'fffe'])
          await client.fetchQuery(commitQuery({ project, id }));
        const path = project.split('/').map(encodeURIComponent).join('/');
        expect(requests(`/${path}/commit/0a1b2c3?reference=fffe&batch=ci`)).toEqual(asked);
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  test('no commit it could name differently from the app', () => {
    expect(requests('/group/repo/commit')).toEqual([]);
    expect(requests('/group/repo/commit/main?reference=v1.2')).toEqual([]);
    expect(requests('/group/repo/commit/0a1b?ref_project=other')).toEqual([]);
    expect(requests('/group/repo/commit/0a1b?reference=0a1b')).toHaveLength(1);
  });
});

test("a page's files are those index.html doesn't load", () => {
  const chunk = (fileName, imports, props) => ({ type: 'chunk', fileName, imports, ...props });
  const bundle = Object.fromEntries([
    chunk('page.js', ['app.js', 'shared.js'], { facadeModuleId: '/qa/webapp/src/Page.jsx', viteMetadata: { importedCss: new Set(['page.css']) } }),
    chunk('shared.js', ['vendor.js', 'page.js']), chunk('app.js', ['vendor.js']), chunk('vendor.js', []),
  ].map(c => [c.fileName, c]));
  expect(page_files(bundle, 'src/Page.jsx', ['app.js', 'vendor.js'])).toEqual(['/page.js', '/page.css', '/shared.js']);
  // renamed, or no longer on demand
  expect(() => page_files(bundle, 'src/Gone.jsx', [])).toThrow('src/Gone.jsx');
});

test('index.html only, with a script that runs by itself', () => {
  const { handler } = earlyLoad().transformIndexHtml;
  const chunk = (name, module) => ({ type: 'chunk', fileName: name, imports: ['main.js'], facadeModuleId: `/qa/webapp/${module}` });
  const bundle = { 'list.js': chunk('list.js', 'src/CiCommitList.jsx'), 'commit.js': chunk('commit.js', 'src/CiCommitResults.jsx'), 'main.js': chunk('main.js', 'src/index.jsx') };
  expect(handler('', { path: '/files.html', bundle })).toBeUndefined();
  const [{ children }] = handler('<script src="/main.js"></script>', { path: '/index.html', bundle });
  window.history.pushState({}, '', '/group/repo/commit/0a1b');
  // as the browser runs it: without this module
  new Function(children)();
  window.history.pushState({}, '', '/');
  expect([...document.head.querySelectorAll('link')].map(link => link.getAttribute('href'))).toEqual(['/commit.js', '/api/v1/commit/0a1b?project=group%2Frepo']);
});
