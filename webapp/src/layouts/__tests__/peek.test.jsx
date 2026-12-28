// Hold Space on a tile (peek.js). With a real pointer, focus and images: e2e/layouts.spec.js
import { fireEvent, render, screen } from '@testing-library/react';

import { useIsPeeked, usePeekKey } from '../peek';

const Tile = ({ run, onClick }) => <li data-run={run} data-peeked={useIsPeeked(run)} data-testid={run}>
  <button type="button" onClick={onClick}>{run}</button>
</li>;
const Page = ({ onClick, children }) => {
  usePeekKey(true);
  return <>
    <ul data-runs-layout="tiles"><Tile run="a" onClick={onClick}/><Tile run="b" onClick={onClick}/></ul>
    <p data-testid="outside">text</p>
    {children}
  </>;
};
const point = (id, movementX = 5) => {
  const event = new MouseEvent('pointermove', { bubbles: true });
  Object.defineProperties(event, { pointerType: { value: 'mouse' }, movementX: { value: movementX }, movementY: { value: 0 } });
  fireEvent(screen.getByTestId(id), event);
};
const peeked = () => ['a', 'b'].filter(run => screen.getByTestId(run).dataset.peeked === 'true');
// whether the browser still does what the key does
const down = (target = document.body, props) => fireEvent.keyDown(target, { key: ' ', ...props });
const up = (target = document.body) => fireEvent.keyUp(target, { key: ' ' });

it('shows the reference of the tile under the pointer, while the key is down', () => {
  render(<Page/>);
  point('a');
  expect(down()).toBe(false);
  expect(peeked()).toEqual(['a']);
  // it repeats, and the page doesn't scroll
  expect(down(document.body, { repeat: true })).toBe(false);
  point('b');
  expect(peeked()).toEqual(['b']);
  point('outside');
  expect(peeked()).toEqual([]);
  point('a');
  up();
  expect(peeked()).toEqual([]);
});

it('leaves the key alone out of the tiles, in text boxes and dialogs, and with modifiers', () => {
  render(<Page><input data-testid="input"/></Page>);
  expect(down()).toBe(true);
  point('a');
  point('outside');
  expect(down()).toBe(true);
  point('a');
  expect(down(screen.getByTestId('input'))).toBe(true);
  expect(down(document.body, { shiftKey: true })).toBe(true);
  const dialog = document.body.appendChild(document.createElement('div'));
  dialog.setAttribute('aria-modal', 'true');
  expect(down()).toBe(true);
  dialog.remove();
  expect(peeked()).toEqual([]);
  expect(down()).toBe(false);
});

it('ignores a page that scrolls under a still pointer', () => {
  render(<Page/>);
  point('a');
  point('b', 0);
  down();
  expect(peeked()).toEqual(['a']);
});

it('forgets the key when people leave the window', () => {
  render(<Page/>);
  point('a');
  down();
  fireEvent.blur(window);
  expect(peeked()).toEqual([]);
  up();
  expect(down()).toBe(false);
});
