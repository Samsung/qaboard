import { screen, within } from '@testing-library/react';

import { BatchesUnavailable } from '../BatchesUnavailable';
import { renderWithProviders } from '../../test-utils';

describe('BatchesUnavailable', () => {
  const situation = { who: 'none', blocked: true, reason: 'no_runner', redo: false, agents: [], agent: null, dispatch: null, branch_note: null };

  it("says what else the page needs in the same callout, after what to do", () => {
    renderWithProviders(<BatchesUnavailable situation={situation} project="proj" note={<>Declare <code>artifacts</code>.</>}/>, { siteConfig: {} });
    const callout = screen.getByTestId('batches-unavailable');
    expect(within(callout).getByTestId('batches-unavailable-note')).toHaveTextContent('Declare artifacts.');
  });

  it('says nothing, its note neither, when batches can start', () => {
    renderWithProviders(<BatchesUnavailable situation={{ ...situation, who: 'server', blocked: false, reason: null }} project="proj" note="Declare artifacts."/>, { siteConfig: {} });
    expect(screen.queryByTestId('batches-unavailable')).toBeNull();
    expect(screen.queryByText('Declare artifacts.')).toBeNull();
  });
});
