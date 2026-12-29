/**
 * The project's Retention page: what applies and who says so, owners change it, admins override it.
 * Run with: cd webapp && npm test -- projectAdmin/__tests__/retention
 */
import { act, screen, fireEvent, waitFor, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history, RouteMatch, matchRoutes } from '../../routing/router';
import { routes } from '../../routing/routes';
import { renderWithProviders } from '../../test-utils';
import { ProjectAdminPage } from '../ProjectAdminPage';
import { days, duration_options, duration_text, form_from, kept_text, retention_from } from '../retention';

const json = (data, status = 200) => Promise.resolve(new Response(JSON.stringify(data), { status, headers: { 'Content-Type': 'application/json' } }));
const alice = { is_logged: true, user_id: 2, user_name: 'alice', is_admin: false };
const root = { is_logged: true, user_id: 1, user_name: 'root', is_admin: true };
const project = 'group/repo/sub';

const rule = props => ({ results: '1month', artifacts: 'forever', keep_artifacts: [], reference_branch: false, source: 'server', source_project: null, capped: false, error: null, ...props });
const retention = props => ({ own: null, own_updated: null, applies: rule(), inherited: rule(), override: null, server: { default: '1month', max: 'forever' }, ...props });
const deletes = props => ({ commits: 3, runs: 1200, bytes: 5e9, runs_unmeasured: 0, artifacts: 0, milestone_batches_kept: 0, newest: '2026-10-01T00:00:00Z', ...props });
const nightly = { when: 'every day at 02:00 (UTC)', next_run_at: '2030-01-01T02:00:00Z', schedule: 'nightly' };

// `state.retention` is what the server has. Saving changes it
const show = ({ state, can_manage = true, user = alice, preview = () => ({ deletes: deletes(), cleanup: nightly, error: null }) }) => {
  const settings = () => ({ project, can_manage, gate: null, retention: state.retention });
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation((url, init = {}) => {
    const { pathname } = new URL(url, 'http://localhost');
    const body = init.body ? JSON.parse(init.body) : null;
    if (pathname.endsWith('/retention/preview')) return json(preview(body));
    if (pathname.endsWith('/retention/override')) { state.retention = { ...state.retention, override: body.override && { ...body.override, project, at: '2026-12-01T00:00:00Z', by: 'root' } }; return json(settings()); }
    if (pathname.endsWith('/settings/retention')) {
      if (state.refuse) return json({ error: state.refuse }, 400);
      state.retention = { ...state.retention, own: body.retention };
      return json(settings());
    }
    if (pathname.endsWith('/project/settings')) return json(settings());
    return json({});
  });
  const path = `/${project}/admin/retention`;
  act(() => history.replace(path));
  const { match } = matchRoutes(routes, path);
  renderWithProviders(<HistoryRouter history={history}><RouteMatch match={match}><ProjectAdminPage/></RouteMatch></HistoryRouter>, { user, siteConfig: {} });
  return { posted: end => fetch.mock.calls.filter(([url]) => url.endsWith(end)).map(([, init]) => JSON.parse(init.body)) };
};

describe('durations', () => {
  it('are read like the server reads them', () => {
    expect(duration_text('2weeks')).toBe('2 weeks');
    expect(duration_text('1month 3d')).toBe('1 month 3 days');
    expect(duration_text('1y')).toBe('1 year');
    expect(days('10min')).toBeCloseTo(10 / 1440);
    expect(days('365days')).toBe(days('1year'));
    expect(kept_text('forever')).toBe('Kept forever');
  });
  it('offers those the server allows, and the one saved', () => {
    expect(duration_options().map(o => o.value)).toEqual(['2weeks', '1month', '3months', '6months', '1year', '2years', 'forever']);
    expect(duration_options({ max: '4months' }).map(o => o.value)).toEqual(['2weeks', '1month', '3months', '4months']);
    expect(duration_options({ saved: '45days' }).map(o => o.value)).toContain('45days');
    expect(duration_options({ saved: '365days' }).map(o => o.label)).toEqual(duration_options().map(o => o.label));
  });
  it('is the same once saved', () => {
    const own = { results: '45days', artifacts: 'results', keep_artifacts: ['a', 'b/*.html'], reference_branch: true };
    expect(retention_from(form_from(own))).toEqual(own);
    expect(retention_from(form_from(null))).toBeNull();
  });
});

describe('Retention page', () => {
  it('says what applies, who says so, and what the next cleanup deletes', async () => {
    show({ can_manage: false, state: { retention: retention({ applies: rule({ results: '1year', artifacts: '1year', keep_artifacts: ['reports'], source: 'parent', source_project: 'group/repo' }) }) } });
    const section = within(await screen.findByRole('region', { name: 'What applies' }));
    expect(section.getAllByText("Deleted 1 year after the commit's last run")).toHaveLength(2);
    expect(section.getByText('reports')).toBeInTheDocument();
    expect(section.getByRole('link', { name: 'group/repo' })).toHaveAttribute('href', '/group/repo/admin/retention');
    await waitFor(() => expect(section.getByTestId('retention-preview')).toHaveTextContent('The next cleanup deletes the files of 1,200 runs, 5.0 GB of runs, up to those last used on'));
    expect(section.getByTestId('retention-preview')).toHaveTextContent('Cleanups run every day at 02:00 (UTC)');
    // not an owner
    expect(screen.queryByRole('button', { name: 'Save' })).not.toBeInTheDocument();
    expect(screen.queryByRole('form', { name: "Administrators' override" })).not.toBeInTheDocument();
  });

  it('says when nothing is deleted: no schedule, or settings it cannot read', async () => {
    show({ can_manage: false, state: { retention: retention() }, preview: () => ({ deletes: deletes({ runs: 0, bytes: 0 }), cleanup: null, error: null }) });
    await waitFor(() => expect(screen.getByTestId('retention-preview')).toHaveTextContent('The next cleanup deletes nothing.'));
    expect(screen.getByTestId('retention-preview')).toHaveTextContent('No cleanup is scheduled on this server');
  });
  it('says why it cannot tell', async () => {
    show({ state: { retention: retention({ applies: rule({ error: 'storage.garbage.after: got 30' }) }) } });
    expect(await screen.findByText(/storage.garbage.after: got 30/)).toBeInTheDocument();
    expect(screen.queryByTestId('retention-preview')).not.toBeInTheDocument();
  });

  it('owners choose, see what it deletes before saving, and go back to inheriting', async () => {
    const state = { retention: retention({ inherited: rule({ results: '1year', artifacts: 'forever', source: 'parent', source_project: 'group/repo' }) }) };
    const { posted } = show({ state, preview: body => ({ deletes: deletes({ runs: body.retention?.results === '3months' ? 7 : 1 }), cleanup: nightly, error: null }) });
    const form = within(await screen.findByRole('form', { name: 'Retention of the project' }));
    expect(form.getByLabelText(/Like group\/repo: results for 1 year, artifacts forever/)).toBeChecked();
    fireEvent.click(form.getByLabelText('Choose for this project and its subprojects'));
    // from what it inherits
    expect(form.getByLabelText('Keep results for')).toHaveValue('1year');
    fireEvent.change(form.getByLabelText('Keep results for'), { target: { value: '3months' } });
    fireEvent.change(form.getByLabelText('Keep artifacts for'), { target: { value: 'results' } });
    fireEvent.change(form.getByLabelText('Artifacts to always keep'), { target: { value: 'reports, build/*.html' } });
    await waitFor(() => expect(form.getByTestId('retention-preview')).toHaveTextContent('With these settings, the next cleanup deletes the files of 7 runs'));
    const chosen = { results: '3months', artifacts: 'results', keep_artifacts: ['reports', 'build/*.html'], reference_branch: false };
    fireEvent.click(form.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(posted('/settings/retention')).toEqual([{ project, retention: chosen }]));
    await waitFor(() => expect(form.getByRole('button', { name: 'Save' })).toBeDisabled());
    fireEvent.click(form.getByLabelText(/Like group\/repo/));
    fireEvent.click(form.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(posted('/settings/retention').at(-1)).toEqual({ project, retention: null }));
  });

  it("shows the server's refusal", async () => {
    show({ state: { retention: retention(), refuse: 'This server keeps results at most 1year' } });
    const form = within(await screen.findByRole('form', { name: 'Retention of the project' }));
    fireEvent.click(form.getByLabelText('Choose for this project and its subprojects'));
    fireEvent.change(form.getByLabelText('Keep results for'), { target: { value: 'forever' } });
    fireEvent.click(form.getByRole('button', { name: 'Save' }));
    expect(await form.findByText('This server keeps results at most 1year')).toBeInTheDocument();
  });

  it('admins override it, and everyone sees why', async () => {
    const state = { retention: retention() };
    const { posted } = show({ state, user: root });
    const form = within(await screen.findByRole('form', { name: "Administrators' override" }));
    expect(form.getByRole('button', { name: 'Override' })).toBeDisabled();
    fireEvent.change(form.getByLabelText('Results'), { target: { value: 'forever' } });
    fireEvent.change(form.getByLabelText('Reason'), { target: { value: 'Audit' } });
    fireEvent.click(form.getByRole('button', { name: 'Override' }));
    await waitFor(() => expect(posted('/retention/override')).toEqual([{ project, override: { results: 'forever', artifacts: null, reason: 'Audit' } }]));
    expect(await screen.findByText("Set by the server's administrators")).toBeInTheDocument();
    expect(screen.getByText('Reason: Audit')).toBeInTheDocument();
    fireEvent.click(await form.findByRole('button', { name: 'Remove the override' }));
    await waitFor(() => expect(posted('/retention/override').at(-1)).toEqual({ project, override: null }));
    await waitFor(() => expect(screen.queryByText("Set by the server's administrators")).not.toBeInTheDocument());
  });
});
