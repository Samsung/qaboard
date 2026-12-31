/**
 * The scrollbar of the list of blocks.
 * Run with: cd webapp && npm test -- simulation
 */
import { render } from '@testing-library/react';

import { ListScroll } from '../ListScroll';

afterEach(() => vi.unstubAllGlobals());

// jsdom has no layout: the test says the sizes, and calls what the browser would
it.each([[300, 289, '11px'], [300, 300, '0px']])('says how wide its scrollbar is: %i wide, %i inside', (offsetWidth, clientWidth, bar) => {
  vi.stubGlobal('ResizeObserver', class {
    constructor(callback) { this.callback = callback; }
    observe(element) {
      if (element.className === 'qa-sim-scroll') Object.entries({ offsetWidth, clientWidth }).forEach(([key, value]) => Object.defineProperty(element, key, { value }));
      this.callback();
    }
    disconnect() {}
  });
  const { container } = render(<ListScroll><p>blocks</p></ListScroll>);
  expect(container.querySelector('.qa-sim-list').style.getPropertyValue('--bar')).toBe(bar);
});
