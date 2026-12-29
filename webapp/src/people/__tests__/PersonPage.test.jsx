/**
 * People's pages (/~lin): who they are, what they ran outside the CI unless asked, their projects linked to the
 * project page filtered on their work.
 * Run with: cd webapp && npm test -- PersonPage
 */
import { fireEvent, screen, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import PersonPage from '../PersonPage';
import { person_project_url, person_url } from '../api';
import { RouteMatch } from '../../routing/router';
import { renderWithProviders } from '../../test-utils';


const viewer = { is_logged: true, user_id: 1, user_name: 'admin', full_name: null, is_admin: true };
const lin = {
  user_name: 'lin', full_name: 'Lin Okafor', public_id: 'abcdefghijklmnop', kind: 'human', status: 'active', has_account: true, is_me: false,
  profile: { title: 'Imaging algorithms engineer', department: 'Camera' }, avatar_url: null, owner: null,
  links: { storage: true, activity: true, admin: false },
};
const commit = { id: 'a'.repeat(40), branch: 'feat/halo', message: 'sharpen: clamp the boost near strong edges' };
const batch = (id, label, extra = {}) => ({
  id, label, project: 'dev/image-pipeline', origin: 'local', user_name: 'lin', latest_output_datetime: new Date().toISOString(), data: {},
  valid_outputs: 2, pending_outputs: 0, running_outputs: 0, failed_outputs: 0, deleted_outputs: 0, aggregated_metrics: {}, commit, ...extra,
});
const projects = { user_name: 'lin', days: 365, projects: [
  { project: 'dev/image-pipeline', batches: 3, ci_batches: 4, commits: 3, last_activity: '2026-12-21T10:00:00Z' },
  { project: 'dev/test-suite', batches: 0, ci_batches: 0, commits: 1, last_activity: '2026-12-20T10:00:00Z' },
] };

const json = (data, status = 200) => new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json', 'X-Has-More': 'false' } });
let person = lin;
const fetchMock = vi.fn(async url => {
  const { pathname, searchParams } = new URL(url, 'http://localhost');
  if (pathname === '/api/v1/people/lin') return json(person);
  if (pathname === '/api/v1/people/lin/projects') return json(projects);
  if (pathname.startsWith('/api/v1/people/')) return json({ error: 'QA-Board knows nobody with this name.' }, 404);
  if (pathname === '/api/v1/batches') {
    if (searchParams.get('status') === 'pending') return json([batch(9, '@lin| sweep', { pending_outputs: 3 })]);
    return json(searchParams.get('origin') ? [batch(1, '@lin| halo-sweep')] : [batch(1, '@lin| halo-sweep'), batch(2, 'default', { origin: 'ci' })]);
  }
  return json({});
});
const requests = path => fetchMock.mock.calls.map(([url]) => new URL(url, 'http://localhost')).filter(url => url.pathname === path);

const renderPage = (user_name = 'lin', search = '') => renderWithProviders(
  <MemoryRouter initialEntries={[`/~${user_name}${search}`]}>
    <RouteMatch match={{ path: '/~:user_name', url: `/~${user_name}`, params: { user_name }, isExact: true }}><PersonPage/></RouteMatch>
  </MemoryRouter>,
  { siteConfig: {}, user: viewer },
);

describe("people's pages", () => {
  beforeEach(() => {
    person = lin;
    fetchMock.mockClear();
    vi.stubGlobal('fetch', fetchMock);
  });
  afterEach(() => vi.unstubAllGlobals());

  it('says who they are, never their email, and links to what the viewer may open', async () => {
    renderPage();
    expect(await screen.findByRole('heading', { level: 1, name: 'Lin Okafor' })).toBeInTheDocument();
    expect(screen.getByText('Imaging algorithms engineer · Camera')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Storage usage' })).toHaveAttribute('href', '/storage?scope=user&user=lin');
    expect(screen.getByRole('button', { name: 'Runs activity' })).toHaveAttribute('href', '/activity?scope=user&user=lin');
    expect(screen.queryByRole('button', { name: 'Manage account' })).not.toBeInTheDocument();
    expect(document.body).not.toHaveTextContent('@example.com');
  });

  it("shows what they ran without the CI's, unless asked", async () => {
    renderPage();
    const list = await screen.findByRole('list', { name: 'Batches' });
    expect(within(list).getByText('halo-sweep')).toBeInTheDocument();
    expect(requests('/api/v1/batches').find(url => !url.searchParams.get('status')).searchParams.get('origin')).toBe('webapp,local');
    expect(requests('/api/v1/batches').every(url => url.searchParams.get('user') === 'lin' && url.searchParams.get('scope') === 'mine')).toBe(true);
    // how many the CI has, from the projects
    expect(await screen.findByLabelText('Include the CI (+4)')).not.toBeChecked();
    expect(within(screen.getByRole('list', { name: 'Running batches' })).getByText('sweep')).toBeInTheDocument();
  });

  it('with ?ci=1, the CI too', async () => {
    renderPage('lin', '?ci=1');
    await screen.findByRole('list', { name: 'Batches' });
    expect(requests('/api/v1/batches').find(url => !url.searchParams.get('status')).searchParams.get('origin')).toBeNull();
    expect(screen.getByLabelText('Include the CI')).toBeChecked();
  });

  it('links projects to the project page, filtered on their work; folds those only from the CI', async () => {
    renderPage();
    const own = await screen.findByRole('list', { name: 'Projects' });
    expect(within(own).getByRole('link', { name: 'dev/image-pipeline' })).toHaveAttribute('href', '/dev/image-pipeline?user=lin&view=batches&hide_ci=1');
    expect(within(own).queryByText('dev/test-suite')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: '1 project only from the CI' }));
    const ci_only = await screen.findByRole('list', { name: 'Projects only from the CI' });
    expect(within(ci_only).getByRole('link', { name: 'dev/test-suite' })).toHaveAttribute('href', '/dev/test-suite?user=lin&view=commits&hide_ci=0');
  });

  it('says when nobody has the name', async () => {
    renderPage('nobody');
    expect(await screen.findByText(/Could not find the person/)).toBeInTheDocument();
  });

  it('people without an account: the runs sent with their name', async () => {
    person = { ...lin, full_name: null, public_id: null, has_account: false, profile: {} };
    renderPage();
    expect(await screen.findByText('no account')).toBeInTheDocument();
  });
});

test('urls', () => {
  expect(person_url('jean.doe')).toBe('/~jean.doe');
  expect(person_project_url('lin', { project: 'a/b c', batches: 0, ci_batches: 2 })).toBe('/a/b%20c?user=lin&view=batches&hide_ci=0');
});
