// What index.html asks for before the app runs (webapp/earlyLoad.js)
import { QueryClient } from '@tanstack/react-query';
import { earlyLoad, load_early, page_files } from '../../earlyLoad.js';
import { anyBatchQuery, commitQuery, projectQuery, siteConfigQuery, userQuery } from '../api/queries';
import { app_paths, project_routes } from '../routing/route_paths';
import { matchRoutes } from '../routing/router';
import { matchAppRoute } from '../routing/routes';

const files = { project: ['/assets/home.js'], commits: ['/assets/list.js'], commit: ['/assets/commit.js', '/assets/commit.css'] };
const hints = (url, vendor = 'Google Inc.') => {
  document.head.replaceChildren();
  const { pathname, search } = new URL(url, 'http://qa');
  load_early(files, { pathname, search }, { vendor });
  return [...document.head.querySelectorAll('link')].map(link => ({ rel: link.rel, as: link.getAttribute('as') ?? link.as, href: link.getAttribute('href') }));
};
const requests = url => hints(url).filter(hint => hint.as === 'fetch').map(hint => hint.href);
afterEach(() => { document.head.replaceChildren(); localStorage.removeItem('qaboard-prefs'); });

describe('index.html asks early for', () => {
  test("the page's files", () => {
    const pages_files = url => hints(url).map(h => h.href).filter(href => href.startsWith('/assets/'));
    expect(pages_files('/group/repo')).toEqual(['/assets/home.js']);
    expect(pages_files('/group/repo/commits')).toEqual(['/assets/list.js']);
    expect(pages_files('/group/repo/commits/feat/x')).toEqual(['/assets/list.js']);
    expect(hints('/group/repo/commit').map(h => h.href)).toEqual(['/assets/commit.js', '/assets/commit.css', '/api/v1/config', '/api/v1/project?project=group%2Frepo', '/api/v1/commit/?project=group%2Frepo']);
  });

  test("in Safari, the page's files only: it would ask for the rest twice", () => {
    expect(hints('/group/repo/commit/0a1b?reference=0c2d', 'Apple Computer, Inc.').map(h => h.href)).toEqual(['/assets/commit.js', '/assets/commit.css']);
    expect(hints('/group/repo', 'Apple Computer, Inc.').map(h => h.href)).toEqual(['/assets/home.js']);
  });

  test('nothing on the other pages', () => {
    for (const url of ['/', '/projects', '/group/repo/inputs', '/group/repo/runs/loss/focal', '/settings/tokens', '/~alice', '/%7Ealice'])
      expect(hints(url)).toEqual([]);
  });

  test("a project's home: the paths the app opens it for, not its own pages", () => {
    const is_home = url => hints(url).some(hint => hint.href === '/assets/home.js');
    for (const url of ['/repo', '/repo/', '/group/repo', '/group/commits-tool', '/group/settings', '/administration', '/settings-tool/repo']) {
      expect(matchAppRoute(url)).toBeFalsy();
      expect(matchRoutes(project_routes, url).route.name).toBe('project');
      expect(is_home(url)).toBe(true);
    }
    // every page of the app: a new one is added to the paths load_early() knows
    for (const path of Object.values(app_paths))
      expect([path, is_home(path.replace(/\/:.*$/, '').replace(':user_name', 'alice'))]).toEqual([path, false]);
    for (const { name, path } of project_routes.filter(route => route.name !== 'project'))
      expect([name, is_home(path.replace(':project_id+', 'group/repo').replace(/\/:.*$/, ''))]).toEqual([name, false]);
  });

  test('what lists of commits wait for, by exactly the URLs the app asks', async () => {
    const asked = [];
    vi.stubGlobal('fetch', vi.fn(async url => { asked.push(url); return new Response('[]'); }));
    try {
      const client = new QueryClient();
      const project = 'group/repo';
      await client.fetchQuery(siteConfigQuery);
      await client.fetchQuery(projectQuery(project));
      await client.fetchQuery(userQuery);
      await client.fetchInfiniteQuery(anyBatchQuery({ project, scope: 'mine', viewer: 1 }));
      await client.fetchInfiniteQuery(anyBatchQuery({ project, scope: 'mine', origin: 'webapp,local', viewer: 1 }));
    } finally {
      vi.unstubAllGlobals();
    }
    const [config, project, user, my_batches, my_runs] = asked;
    expect(requests('/group/repo')).toEqual(asked);
    expect(requests('/group/repo/commits')).toEqual(asked);
    // a branch's are everyone's
    expect(requests('/group/repo/commits/main')).toEqual([config, project, user]);
    // the link says it
    expect(requests('/group/repo/commits?view=commits')).toEqual([config, project, user, my_runs]);
    expect(requests('/group/repo/commits?hide_ci=0')).toEqual([config, project, user, my_batches]);
    // or people's preferences
    const prefer = state => localStorage.setItem('qaboard-prefs', JSON.stringify({ state }));
    prefer({ listView: 'commits', listHideCi: { 'group/repo': false } });
    expect(requests('/group/repo/commits')).toEqual([config, project, user]);
    prefer({ listView: null, listHideCi: { other: true } });
    expect(requests('/group/repo/commits')).toEqual(asked);
    localStorage.setItem('qaboard-prefs', 'not JSON');
    expect(requests('/group/repo/commits')).toEqual(asked);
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
  const bundle = { 'home.js': chunk('home.js', 'src/runs/ProjectHome.jsx'), 'list.js': chunk('list.js', 'src/commitLists/CiCommitList.jsx'), 'commit.js': chunk('commit.js', 'src/commitPage/CiCommitResults.jsx'), 'main.js': chunk('main.js', 'src/index.jsx') };
  expect(handler('', { path: '/files.html', bundle })).toBeUndefined();
  const html = handler('<title>QA</title><link rel="stylesheet" href="/main.css"><script src="/main.js"></script>', { path: '/index.html', bundle });
  const [, children] = /<script>(.*?)<\/script>/s.exec(html);
  // browsers wait for the stylesheets before a script to run it
  expect(html.indexOf(children)).toBeLessThan(html.indexOf('main.css'));
  window.history.pushState({}, '', '/group/repo/commit/0a1b');
  // as the browser runs it: without this module. jsdom says it's Safari
  vi.spyOn(window.navigator, 'vendor', 'get').mockReturnValue('Google Inc.');
  new Function(children)();
  vi.restoreAllMocks();
  window.history.pushState({}, '', '/');
  expect([...document.head.querySelectorAll('link')].map(link => link.getAttribute('href'))).toEqual(['/commit.js', '/api/v1/config', '/api/v1/project?project=group%2Frepo', '/api/v1/commit/0a1b?project=group%2Frepo', '/api/v1/commit/?project=group%2Frepo']);
});
