import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { createOpenCards } from '../openCards';

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

it('frees cards off screen when another opens', () => {
  const cards = createOpenCards();
  const [a, b, c] = [vi.fn(), vi.fn(), vi.fn()];
  cards.opened(a);
  cards.opened(b);
  cards.setVisible(a, false);
  expect(a).not.toHaveBeenCalled();
  cards.opened(c);
  expect(a).toHaveBeenCalledTimes(1);
  expect(b).not.toHaveBeenCalled();
});

it('or after a while, unless they are back or closed', () => {
  const cards = createOpenCards({ delay: 1000 });
  const [a, b, c] = [vi.fn(), vi.fn(), vi.fn()];
  for (const card of [a, b, c]) cards.opened(card);
  for (const card of [a, b, c]) cards.setVisible(card, false);
  vi.advanceTimersByTime(500);
  cards.setVisible(b, true);
  cards.closed(c);
  vi.advanceTimersByTime(5000);
  expect(a).toHaveBeenCalledTimes(1);
  expect(b).not.toHaveBeenCalled();
  expect(c).not.toHaveBeenCalled();
});
