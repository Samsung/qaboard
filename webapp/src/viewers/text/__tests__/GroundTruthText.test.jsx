import { fireEvent, screen, within } from '@testing-library/react';

import TextViewer from '../../textViewer';
import { renderWithProviders } from '../../../test-utils';

vi.mock('../../../components/MonacoEditor', () => ({
  default: ({ value }) => <pre data-testid="editor">{value}</pre>,
  MonacoDiffEditor: ({ original, value }) => <pre data-testid="diff">{original} ➡️ {value}</pre>,
  preloadMonaco: () => {},
}));

const files = { '/new/a.txt': 'the hat sat now', '/ref/a.txt': 'the cat sat off', '/new/truth.txt': 'the cat sat on' };
beforeEach(() => {
  vi.stubGlobal('fetch', vi.fn(async url => url in files ? new Response(files[url]) : new Response('', { status: 404, statusText: 'NOT FOUND' })));
});
afterEach(() => vi.unstubAllGlobals());
const render = props => renderWithProviders(<TextViewer path="a.txt" path_groundtruth="truth.txt" output_new={{ output_dir_url: '/new' }} output_ref={{ output_dir_url: '/ref' }} {...props}/>);

describe('a text with a ground truth', () => {
  it("shows each version's errors, and goes to the new ones", async () => {
    render();
    const text = await screen.findByRole('region', { name: 'Differences with the ground truth' });
    expect(screen.getByText('2 errors in 4 words (50%)')).toBeInTheDocument();
    expect(screen.getByText('1 error in 4 words (25%)')).toBeInTheDocument();
    expect(within(text).getByText('hat').closest('[data-only]')).toHaveAttribute('data-only', 'new');
    // wrong in both
    expect(within(text).getByText('now').closest('[data-only]')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Next new error' }));
    expect(text.querySelector('[data-only][class*=current]')).toHaveTextContent('hat cat');
  });

  it('still diffs with the reference', async () => {
    render();
    fireEvent.click(await screen.findByRole('radio', { name: 'Diff with reference' }));
    expect(await screen.findByTestId('diff')).toHaveTextContent('the cat sat off ➡️ the hat sat now');
  });

  it('works without a reference', async () => {
    render({ output_ref: undefined });
    expect(await screen.findByText('2 errors in 4 words (50%)')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Next error' })).toBeInTheDocument();
  });

  it("says when the run doesn't have the ground truth, and shows the text", async () => {
    render({ manifests: { new: { 'a.txt': {} } } });
    expect(await screen.findByTestId('diff')).toBeInTheDocument();
    expect(screen.getByText(/This run has no/)).toHaveTextContent('This run has no truth.txt.');
  });
});
