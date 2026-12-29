/**
 * The integrations' buttons follow what the server's admins let it do (integrations/serverActions.js).
 * Run with: cd webapp && npm test -- components/__tests__/integrations
 */
import { screen } from '@testing-library/react';
import { renderWithProviders } from '../../test-utils';
import { IntegrationsMenus } from '../integrations';
import { action_off, integration_action } from '../serverActions';

const integrations = [
  { in_menu: false, text: 'Nightly', githubActions: { workflow: 'nightly.yml' } },
  { in_menu: false, text: 'Notify', webhook: { url: 'https://hooks.example.com/x' } },
  { in_menu: false, text: 'Docs', href: 'https://docs.example.com' },
];
const menus = siteConfig => renderWithProviders(
  <ul><IntegrationsMenus project="org/repo" project_data={{}} commit={{ id: "abc123" }} integrations={integrations} triggerIntegration={() => () => {}} /></ul>,
  { siteConfig },
);
// disabled entries are text, not buttons
const entry = text => screen.getByText(text).closest('a, button, [aria-disabled]');

describe('server actions', () => {
  it('everything is on for servers that say nothing', () => {
    expect(action_off({}, 'ci_jobs')).toBe(false);
    expect(action_off(undefined, 'webhooks')).toBe(false);
    expect(action_off({ server_actions: { ci_jobs: false } }, 'ci_jobs')).toBe(true);
    expect(integration_action(integrations[0])).toBe('ci_jobs');
    expect(integration_action(integrations[1])).toBe('webhooks');
    expect(integration_action(integrations[2])).toBeNull();
    // a link that also describes a request is a link
    expect(integration_action({ href: '/x', webhook: {} })).toBeNull();
  });

  it('offers the buttons by default', () => {
    menus();
    expect(entry('Nightly')).not.toHaveClass('bp6-disabled');
    expect(entry('Notify')).not.toHaveClass('bp6-disabled');
  });

  it("doesn't offer what the admins turned off, and says why", () => {
    menus({ server_actions: { ci_jobs: false, webhooks: false } });
    expect(entry('Nightly')).toHaveClass('bp6-disabled');
    expect(entry('Nightly').tagName).toBe('DIV');
    expect(screen.getByText('Nightly')).toHaveAttribute('title', expect.stringContaining("doesn't start CI jobs"));
    expect(entry('Notify')).toHaveClass('bp6-disabled');
    expect(entry('Docs')).not.toHaveClass('bp6-disabled');
  });
});

describe('status tags', () => {
  const tag_link = (integration, data) => {
    const key = integration.text;
    renderWithProviders(
      <ul><IntegrationsMenus project="org/repo" project_data={{}} commit={{ id: "abc123" }} integrations={[{ in_menu: false, ...integration }]}
        integrationStatuses={{ [key]: { is_loaded: true, data } }} triggerIntegration={() => () => {}} /></ul>,
    );
    return screen.getByRole('link', { name: '' }).getAttribute('href');
  };

  it("links a CI job's tag to its page, not to where it waited", () => {
    // what the Jenkins trigger answers: its queue item, and the build once Jenkins started it
    const data = { status: 'pending', url: 'http://jenkins/queue/item/7/', web_url: 'http://jenkins/job/x/12/' };
    expect(tag_link({ text: 'Windows', jenkins: { build_url: 'http://jenkins/job/x' } }, data)).toBe('http://jenkins/job/x/12/');
  });

  it("links a Jenkins build still queued to its queue item's page", () => {
    const data = { status: 'pending', url: 'http://jenkins/queue/item/7/api/json', why: 'Waiting for next available executor' };
    expect(tag_link({ text: 'Windows', jenkins: { build_url: 'http://jenkins/job/x' } }, data)).toBe('http://jenkins/queue/item/7');
  });

  it("links a webhook's tag to the `url` of its answer", () => {
    const data = { status: 'running', url: 'https://bench.example.com/jobs/3', web_url: 'https://bench.example.com/' };
    expect(tag_link({ text: 'Bench', webhook: { url: 'https://bench.example.com/api' } }, data)).toBe('https://bench.example.com/jobs/3');
  });
});
