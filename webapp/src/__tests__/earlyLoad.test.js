// What index.html asks for before the app runs (webapp/earlyLoad.js)
import { QueryClient } from '@tanstack/react-query';
import { earlyLoad, load_early, page_files } from '../../earlyLoad.js';
import { commitQuery, projectQuery, siteConfigQuery } from '../api/queries';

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
    expect(hints('/group/repo/commit').map(h => h.href)).toEqual(['/assets/commit.js', '/assets/commit.css', '/api/v1/config', '/api/v1/project?project=group%2Frepo', '/api/v1/commit/?project=group%2Frepo']);
  });

  test('nothing on the other pages', () => {
    for (const url of ['/', '/projects', '/group/repo', '/group/repo/inputs', '/settings/tokens', '/group/commits-tool'])
      expect(hints(url)).toEqual([]);
  });

  // else browsers download them twice: thousands of runs, for big commits
  test('the configuration, the project and the commits compared, by exactly the URLs the app asks', async () => {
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
        client.clear();
        await client.fetchQuery(siteConfigQuery);
        await client.fetchQuery(projectQuery(project));
        for (const id of ['0a1b2c3', 'fffe', undefined])
          await client.fetchQuery(commitQuery({ project, id }));
        const [config, project_data, commit, given_reference, default_reference] = asked;
        const path = project.split('/').map(encodeURIComponent).join('/');
        expect(requests(`/${path}/commit/0a1b2c3?reference=fffe&batch=ci`)).toEqual([config, project_data, commit, given_reference]);
        // without a reference in the link, the page compares with the default one
        expect(requests(`/${path}/commit/0a1b2c3?batch=ci`)).toEqual([config, project_data, commit, default_reference]);
      }
    } finally {
      vi.unstubAllGlobals();
    }
  });

  test('no commit it could name differently from the app', () => {
    const commits = url => requests(url).filter(asked => asked.startsWith('/api/v1/commit/'));
    // the page's commit and its reference: the latest of the reference branch
    expect(commits('/group/repo/commit')).toEqual(['/api/v1/commit/?project=group%2Frepo']);
    expect(commits('/group/repo/commit/main')).toEqual(['/api/v1/commit/?project=group%2Frepo']);
    // no reference
    expect(commits('/group/repo/commit/0a1b?reference=')).toEqual(['/api/v1/commit/0a1b?project=group%2Frepo']);
    expect(commits('/group/repo/commit/main?reference=v1.2')).toEqual([]);
    expect(commits('/group/repo/commit/0a1b?ref_project=other')).toEqual([]);
    expect(commits('/group/repo/commit/0a1b?reference=0a1b')).toHaveLength(1);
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
  const html = handler('<title>QA</title><link rel="stylesheet" href="/main.css"><script src="/main.js"></script>', { path: '/index.html', bundle });
  const [, children] = /<script>(.*?)<\/script>/s.exec(html);
  // browsers wait for the stylesheets before a script to run it
  expect(html.indexOf(children)).toBeLessThan(html.indexOf('main.css'));
  window.history.pushState({}, '', '/group/repo/commit/0a1b');
  // as the browser runs it: without this module
  new Function(children)();
  window.history.pushState({}, '', '/');
  expect([...document.head.querySelectorAll('link')].map(link => link.getAttribute('href'))).toEqual(['/commit.js', '/api/v1/config', '/api/v1/project?project=group%2Frepo', '/api/v1/commit/0a1b?project=group%2Frepo', '/api/v1/commit/?project=group%2Frepo']);
});
