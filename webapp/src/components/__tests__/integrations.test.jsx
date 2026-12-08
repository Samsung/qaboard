/**
 * The integrations' buttons follow what the server's admins let it do (serverActions.js).
 * Run with: cd webapp && npm test -- components/__tests__/integrations
 */
import { screen } from '@testing-library/react';
import { renderWithProviders } from '../../test-utils';
import { IntegrationsMenus } from '../integrations';
import { action_off, integration_action } from '../../serverActions';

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
