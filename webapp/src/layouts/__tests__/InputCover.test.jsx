// The picture of a run's input, in place of an image of its own
import { act, screen } from '@testing-library/react';

import { renderWithProviders } from '../../test-utils';
import { InputCover } from '../InputCover';

afterEach(() => vi.unstubAllGlobals());

const output = { id: 1, output_dir_url: '/s/1', metrics: {}, test_input_id: 7, test_input_database: '/data', test_input_path: 'night/1.jpg' };
const render = (changes, state) => renderWithProviders(<InputCover project="p" output={{ ...output, ...changes }} side={360} ratio={1.5} state={state}>metrics</InputCover>);
const picture = () => screen.getByTestId('input-cover');

test('it says what it is once it shows', () => {
  render();
  expect(picture()).toHaveAttribute('src', '/api/v1/inputs/7/thumbnail?project=p&size=360');
  expect(screen.queryByText('Input')).not.toBeInTheDocument();
  act(() => { picture().dispatchEvent(new Event('load')); });
  expect(screen.getByText('Input')).toBeInTheDocument();
  expect(screen.queryByText('metrics')).not.toBeInTheDocument();
});

test('a run that failed keeps its icon over it', () => {
  render({}, <span>failed</span>);
  act(() => { picture().dispatchEvent(new Event('load')); });
  expect(screen.getByText('failed')).toBeInTheDocument();
  expect(screen.queryByText('Input')).not.toBeInTheDocument();
});

test('without one, its metrics; the others of the same folder and format do not ask', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify({ reason: 'not-listable' }), { status: 403 })));
  const { unmount } = render();
  act(() => { picture().dispatchEvent(new Event('error')); });
  expect(await screen.findByText('metrics')).toBeInTheDocument();
  unmount();
  render({ test_input_id: 8, test_input_path: 'day/2.jpg' });
  expect(screen.getByText('metrics')).toBeInTheDocument();
  expect(screen.queryByTestId('input-cover')).not.toBeInTheDocument();
});

test('texts and older servers have none', () => {
  render({ test_input_path: 'prompt.txt' });
  render({ test_input_id: undefined });
  expect(screen.getAllByText('metrics')).toHaveLength(2);
  expect(screen.queryByTestId('input-cover')).not.toBeInTheDocument();
});
