/**
 * The bar of the home page and Explore: the server's name and logo (web.app_name, web.logo_url), like the project pages'.
 * Run with: cd webapp && npm test -- siteNavbar
 */
import { screen, within } from '@testing-library/react';
import { unstable_HistoryRouter as HistoryRouter } from 'react-router';

import { history } from '../../routing/router';
import { renderWithProviders } from '../../test-utils';
import { SiteNavbar } from '../ExplorePage';

const renderBar = siteConfig => renderWithProviders(<HistoryRouter history={history}><SiteNavbar/></HistoryRouter>, { siteConfig });

describe('SiteNavbar', () => {
  it("shows the server's name and logo", () => {
    const { container } = renderBar({ app_name: 'Acme Quality', logo_url: '/logo.svg' });
    const banner = screen.getByRole('banner');
    expect(within(banner).getByRole('link', { name: 'Acme Quality' })).toHaveAttribute('href', '/');
    expect(within(banner).queryByText('QA-Board')).not.toBeInTheDocument();
    expect(container.querySelector('img[src="/logo.svg"]')).toBeInTheDocument();
  });

  it('is QA-Board by default', () => {
    renderBar({});
    expect(within(screen.getByRole('banner')).getByRole('link', { name: 'QA-Board' })).toBeInTheDocument();
  });
});
