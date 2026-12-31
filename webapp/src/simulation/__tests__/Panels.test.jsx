/**
 * The windows of a simulation, that close to a strip.
 * Run with: cd webapp && npm test -- simulation
 */
import { fireEvent, render, screen } from '@testing-library/react';

import { CloseArrow, ClosedPanel, columns_of, usePanels } from '../Panels';
import { usePrefsStore } from '../../stores/prefs';

const sides = { blocks: ['left'], params: ['left', 'right'], images: ['right'] };
const Desk = ({ images_out }) => {
  const panels = usePanels(images_out);
  return <div data-testid="desk" data-columns={panels.columns}>{Object.entries(sides).map(([name, to]) => panels.closed[name]
    ? <ClosedPanel key={name} {...{ panels, name }} label={name}/>
    : <div key={name}>{to.map(side => <CloseArrow key={side} {...{ panels, name }} label={name} to={side}/>)}</div>)}</div>;
};
const click = name => fireEvent.click(screen.getByRole('button', { name }));
const names = () => screen.getAllByRole('button').map(button => button.getAttribute('aria-label'));

afterEach(() => usePrefsStore.setState({ simulationClosed: {} }));

it('gives the room of a closed window to the one it goes away from, and the third stays', () => {
  expect(columns_of({})).toBe('minmax(368px, 1fr) minmax(280px, 0.85fr) minmax(320px, 1.5fr)');
  expect(columns_of({ params: 'left' })).toBe('minmax(368px, 1fr) 30px minmax(320px, 2.35fr)');
  expect(columns_of({ params: 'right' })).toBe('minmax(368px, 1.85fr) 30px minmax(320px, 1.5fr)');
  expect(columns_of({ blocks: 'left' })).toBe('30px minmax(280px, 0.85fr) minmax(320px, 2.5fr)');
  expect(columns_of({ images: 'right' })).toBe('minmax(368px, 1fr) minmax(280px, 1fr) 30px');
  // many streams: the blocks get the room they need, up to almost half
  expect(columns_of({}, 520)).toBe('minmax(max(368px, min(520px, 46%, 100% - 606px)), 1fr) minmax(280px, 0.85fr) minmax(320px, 1.5fr)');
  // and more to show whole names
  expect(columns_of({}, 900, true)).toMatch(/^minmax\(max\(368px, min\(900px, 100% - 606px\)\), 1fr\)/);
  expect(columns_of({}, 300)).toBe(columns_of({}));
  expect(columns_of({ blocks: 'left', params: 'right' })).toMatch(/^30px 30px minmax\(320px, 3\.35/);
});

it('closes windows and opens them again, but not the last one', () => {
  render(<Desk/>);
  expect(names()).toEqual(['Close blocks to the left', 'Close params to the left', 'Close params to the right', 'Close images to the right']);
  click('Close params to the right');
  click('Close blocks to the left');
  expect(names()).toEqual(['Open blocks', 'Open params']);
  expect(usePrefsStore.getState().simulationClosed).toMatchObject({ blocks: 'left', params: 'right' });
  click('Open params');
  expect(names()).toContain('Close images to the right');
});

it('closes the parameters only away from a window that is open', () => {
  render(<Desk/>);
  click('Close images to the right');
  expect(names()).toEqual(['Close blocks to the left', 'Close params to the right', 'Open images']);
  click('Open images');
  click('Close blocks to the left');
  expect(names()).toEqual(['Open blocks', 'Close params to the left', 'Close images to the right']);
});

it('opens the parameters when the images leave and the others are closed', () => {
  usePrefsStore.setState({ simulationClosed: { blocks: 'left', params: 'left' } });
  render(<Desk images_out/>);
  expect(names()).toEqual(['Open blocks', 'Open images']);
});
