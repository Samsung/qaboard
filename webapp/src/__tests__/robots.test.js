// Which pages search engines may list: the regexes of nginx's configuration, against the app's URLs (routing/route_paths.js)
import fs from 'node:fs';
import path from 'node:path';
import { app_paths, project_routes, route_paths } from '../routing/route_paths';

const root = path.join(import.meta.dirname, '../../..');
const conf = fs.readFileSync(path.join(root, 'services/nginx/conf.d/qaboard-robots.conf'), 'utf8');
const regexes = [...conf.matchAll(/^\s*"~(.*)" "noindex";$/gm)].map(match => new RegExp(match[1]));
const noindex = url => regexes.some(regex => regex.test(url));

// a URL of each page: ":section(a|b)?" gives one with a, one with b and one without, other parameters are "1"
const urls = pattern => {
  const choice = pattern.match(/\/:\w+\(([a-z|-]+)\)(\?)?/);
  if (choice) return [...choice[1].split('|').map(value => `/${value}`), ...(choice[2] ? [''] : [])]
    .flatMap(value => urls(pattern.replace(choice[0], () => value)));
  return [pattern.replace('/:project_id+', '/kitefin/vision').replace(/:\w+(\([^)]*\))?[+*?]?/g, '1')];
};

// Any new page of the app must be in one of the two lists: here, or in nginx's configuration
const LISTED_APP_PAGES = ['explore', 'person', 'login'];
const UNLISTED_PROJECT_PAGES = ['project_admin', 'access'];

test('settings and administration pages are not for search engines', () => {
  expect(regexes).toHaveLength(4);
  const pages = Object.entries(app_paths).filter(([name]) => !LISTED_APP_PAGES.includes(name)).map(([, pattern]) => pattern);
  const all = [...pages, ...UNLISTED_PROJECT_PAGES.map(name => route_paths[name])].flatMap(urls)
    .flatMap(url => [url, `${url}/`, `${url}?tab=1`]);
  expect(all).toContain('/kitefin/vision/admin/storage');
  expect(all.filter(url => !noindex(url))).toEqual([]);
});

test('results are', () => {
  const pages = [...LISTED_APP_PAGES.map(name => app_paths[name]),
    ...project_routes.filter(({ name }) => !UNLISTED_PROJECT_PAGES.includes(name)).map(({ path }) => path)];
  const all = ['/', '/team/admin', '/team/access-control', '/team/admin/tools', '/administration/commits', '/kitefin?next=/x/access', ...pages.flatMap(urls)];
  expect(all.filter(noindex)).toEqual([]);
});

test('the sign-in page is, once', () => {
  expect(noindex('/login')).toBe(false);
  expect(['/login?next=%2Fkitefin%2Fcommit%2Fb3d76ed%3Ffilter%3Da', '/login?signup=1', '/login/?next=%2F'].filter(url => !noindex(url))).toEqual([]);
});

test('robots.txt lets search engines read that', () => {
  const robots = fs.readFileSync(path.join(root, 'webapp/public/robots.txt'), 'utf8');
  expect(robots.split('\n').filter(line => line && !line.startsWith('#'))).toEqual(['User-agent: *', 'Disallow:']);
});
