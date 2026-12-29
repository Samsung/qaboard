/**
 * The scrollbar of the list of blocks.
 * Run with: cd webapp && npm test -- simulation
 */
import { fireEvent, render } from '@testing-library/react';

import { ListScroll } from '../ListScroll';

// jsdom has no layout: the test says the sizes, and calls what the browser would
const show = sizes => {
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback) { this.callback = callback; }
    observe(element) {
      if (element.className === 'qa-sim-scroll') Object.entries(sizes).forEach(([key, value]) => Object.defineProperty(element, key, { value }));
      this.callback();
    }
    disconnect() {}
  });
  const { container } = render(<ListScroll><p>blocks</p></ListScroll>);
  return { list: container.querySelector('.qa-sim-scroll'), lane: () => container.querySelector('.qa-sim-lane') };
};
afterEach(() => vi.unstubAllGlobals());

it('follows the list', () => {
  const { list, lane } = show({ scrollHeight: 300, clientHeight: 100 });
  expect(lane().style.getPropertyValue('--at')).toBe('0');
  list.scrollTop = 50;
  fireEvent.scroll(list);
  expect(lane().style.getPropertyValue('--at')).toBe('0.25');
});

it('is not there when all the blocks fit', () => {
  expect(show({ scrollHeight: 100, clientHeight: 100 }).lane()).toBeNull();
});
