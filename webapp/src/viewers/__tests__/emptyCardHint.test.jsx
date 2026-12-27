/**
 * Why a run's card shows no visualization: none declared, all hidden, or none with files in the run.
 * Run with: cd webapp && npm test -- emptyCardHint
 */
import { render, screen, fireEvent } from '@testing-library/react';

import { EmptyCardHint } from '../OutputCard';

const views = [
  { name: 'Output', path: ':frame/output.jpg', default_hidden: true },
  { name: 'Debug', path: 'debug.png', default_hidden: true },
];
const hidden = view => !view.default_hidden;

test('nothing when a visualization with files is shown', () => {
  const { container } = render(<EmptyCardHint views={views} is_shown={() => true} has_files={() => true} onShow={vi.fn()}/>);
  expect(container).toBeEmptyDOMElement();
});

test('says nothing is declared', () => {
  render(<EmptyCardHint views={[]} is_shown={hidden} has_files={() => true}/>);
  expect(screen.getByText(/has no visualizations set up/)).toBeInTheDocument();
});

test('offers to show the hidden visualizations that have files', () => {
  const onShow = vi.fn();
  render(<EmptyCardHint views={views} is_shown={hidden} has_files={view => view.name === 'Output' || view.name === 'Debug'} onShow={onShow}/>);
  expect(screen.getByTestId('empty-card-hidden')).toHaveTextContent('Its 2 visualizations are hidden');
  fireEvent.click(screen.getByRole('button', { name: 'Output' }));
  expect(onShow).toHaveBeenLastCalledWith(['Output']);
  fireEvent.click(screen.getByRole('button', { name: 'Show all 2' }));
  expect(onShow).toHaveBeenLastCalledWith(['Output', 'Debug']);
});

test('hidden visualizations without files in the run are not offered', () => {
  render(<EmptyCardHint views={views} is_shown={hidden} has_files={view => view.name === 'Debug'} onShow={vi.fn()}/>);
  expect(screen.getByTestId('empty-card-hidden')).toHaveTextContent('Its visualization is hidden');
  expect(screen.queryByRole('button', { name: 'Output' })).toBeNull();
});

test('says when no visualization matches the run files', () => {
  render(<EmptyCardHint views={views} is_shown={() => true} has_files={() => false} onShow={vi.fn()}/>);
  expect(screen.getByTestId('empty-card-no-files')).toHaveTextContent('None of the project\'s 2 visualizations has files in this run (:frame/output.jpg, debug.png)');
});

test('without onShow, only says why', () => {
  render(<EmptyCardHint views={views} is_shown={hidden} has_files={() => true}/>);
  expect(screen.queryByRole('button', { name: 'Show all 2' })).toBeNull();
});

test('suggests visualizations from the run files when none matches', () => {
  const onAdd = vi.fn();
  const manifest = { '000/depth.png': {}, '001/depth.png': {}, 'log.txt': {} };
  render(<EmptyCardHint views={views} is_shown={() => true} has_files={() => false} onShow={vi.fn()} manifest={manifest} onAdd={onAdd}/>);
  fireEvent.click(screen.getByRole('button', { name: ':frame/depth.png' }));
  expect(onAdd).toHaveBeenCalledWith({ name: 'Depth', path: ':frame/depth.png', added: true });
});

test('no suggestion while hidden visualizations would show the files', () => {
  render(<EmptyCardHint views={views} is_shown={hidden} has_files={() => true} onShow={vi.fn()} manifest={{ 'a.png': {} }} onAdd={vi.fn()}/>);
  expect(screen.queryByTestId('empty-card-suggestions')).toBeNull();
});
