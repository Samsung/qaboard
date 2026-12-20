// Signed out, the server leaves out of /api/v1/config how it's set up (path mappings, git hosts...): signing in or
// out fetches it again.
import { QueryClient, QueryObserver } from '@tanstack/react-query';

import { siteConfigQuery } from '../../api/queries';
import { signIn, signOut } from '../api';

const json = body => new Response(JSON.stringify(body), { status: 200, headers: { 'Content-Type': 'application/json' } });

let queryClient, signed_in, unsubscribe;
beforeEach(() => {
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  signed_in = false;
  vi.stubGlobal('fetch', vi.fn(async url => {
    const path = new URL(url, 'http://localhost').pathname;
    if (path === '/api/v1/config') return json({ cli_requirements: signed_in ? ['qaboard', 'qaboard-site'] : ['qaboard'], path_mappings: signed_in ? [['\\\\share', '/mnt']] : [] });
    if (path === '/api/v1/user/auth/') { signed_in = true; return json({ user_id: 1, user_name: 'alice', is_admin: false }); }
    if (path === '/api/v1/user/logout/') { signed_in = false; return json({ status: 'OK' }); }
    if (path === '/api/v1/user/me/') return json(signed_in ? { is_authenticated: true, user_id: 1, user_name: 'alice' } : { is_authenticated: false });
    return new Response('{}', { status: 404 });
  }));
  // a page that shows the configuration (useSiteConfig)
  unsubscribe = new QueryObserver(queryClient, siteConfigQuery).subscribe(() => {});
});
afterEach(() => {
  unsubscribe();
  queryClient.clear();
  vi.unstubAllGlobals();
});

const requirements = () => queryClient.getQueryData(siteConfigQuery.queryKey)?.cli_requirements;

test('the site configuration is fetched again when users sign in and out', async () => {
  await vi.waitFor(() => expect(requirements()).toEqual(['qaboard']));
  await signIn(queryClient, { username: 'alice', password: 'secret' });
  await vi.waitFor(() => expect(requirements()).toEqual(['qaboard', 'qaboard-site']));
  await signOut(queryClient);
  await vi.waitFor(() => expect(requirements()).toEqual(['qaboard']));
  expect(queryClient.getQueryData(siteConfigQuery.queryKey).path_mappings).toEqual([]);
});
