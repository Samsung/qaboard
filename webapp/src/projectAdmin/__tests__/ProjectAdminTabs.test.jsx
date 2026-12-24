/**
 * The tabs at the top of a project's Admin pages: links to each page, the current one marked.
 * Run with: cd webapp && npm test -- ProjectAdminTabs
 */
import { act, fireEvent, screen, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../router';
import { renderWithProviders } from '../../test-utils';
import { ProjectAdminTabs, project_admin_pages } from '../ProjectAdminTabs';


const renderTabs = props => {
  act(() => history.replace('/'));
  renderWithProviders(<HistoryRouter history={history}><ProjectAdminTabs {...props}/></HistoryRouter>);
  return within(screen.getByRole('navigation', { name: 'Project admin' }));
};

test('links to the Admin pages, and says which one is shown', () => {
  const tabs = renderTabs({ project: 'group/repo', current: 'gate' });
  const access = tabs.getByRole('link', { name: 'Access' });
  const gate = tabs.getByRole('link', { name: 'Quality gate' });
  const retention = tabs.getByRole('link', { name: 'Retention' });
  const storage = tabs.getByRole('link', { name: 'Storage' });
  const secrets = tabs.getByRole('link', { name: 'Secrets' });
  const audit = tabs.getByRole('link', { name: 'Audit log' });
  expect(tabs.getAllByRole('link')).toEqual([access, gate, retention, storage, secrets, audit]);
  expect(secrets).toHaveAttribute('href', '/group/repo/admin/secrets');
  expect(retention).toHaveAttribute('href', '/group/repo/admin/retention');
  expect(storage).toHaveAttribute('href', '/group/repo/admin/storage');
  expect(audit).toHaveAttribute('href', '/group/repo/admin/audit');
  expect(access).toHaveAttribute('href', '/group/repo/access');
  expect(access).not.toHaveAttribute('aria-current');
  expect(gate).toHaveAttribute('href', '/group/repo/admin/gate');
  expect(gate).toHaveAttribute('aria-current', 'page');
});

test('navigates within the app', () => {
  const tabs = renderTabs({ project: 'group/repo', current: 'access' });
  expect(tabs.getByRole('link', { name: 'Access' })).toHaveAttribute('aria-current', 'page');
  // handled by the router: the browser doesn't reload the app
  expect(fireEvent.click(tabs.getByRole('link', { name: 'Quality gate' }))).toBe(false);
  expect(window.location.pathname).toBe('/group/repo/admin/gate');
});

test('escapes what project ids can have', () => {
  expect(project_admin_pages('group/my repo#1').map(page => page.to)).toEqual(['/group/my%20repo%231/access', '/group/my%20repo%231/admin/gate', '/group/my%20repo%231/admin/retention', '/group/my%20repo%231/admin/storage', '/group/my%20repo%231/admin/secrets', '/group/my%20repo%231/admin/audit']);
});
