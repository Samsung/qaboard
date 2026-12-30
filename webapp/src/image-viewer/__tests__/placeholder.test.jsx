// The small version of an image shown while its pixels load
import { afterEach, beforeEach, describe, it, expect, vi } from 'vitest';
import { act, render } from '@testing-library/react';

import { Placeholder } from '../placeholder';

const controller = { onDraw: () => () => {}, imageTransform: () => null, images: {} };
const show = props => <Placeholder controller={controller} url="/small.jpg" larger="/larger.jpg" image={null} loaded={false} {...props}/>;
const shown = container => container.querySelector('img')?.getAttribute('src') ?? null;

describe('the placeholder', () => {
  let asked;
  beforeEach(() => {
    vi.useFakeTimers();
    asked = [];
    vi.stubGlobal('Image', class extends EventTarget {
      set src(url) {
        if (!url) return;
        asked.push(url);
        queueMicrotask(() => this.dispatchEvent(new Event('load')));
      }
    });
  });
  afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); });

  it("stays until the image's own pixels are all there once, then not when more of them load, until another image", () => {
    const { container, rerender } = render(show());
    expect(shown(container)).toBe('/small.jpg');
    rerender(show({ image: 'a' }));
    expect(shown(container)).toBe('/small.jpg');
    rerender(show({ image: 'a', loaded: true }));
    expect(shown(container)).toBe(null);
    // the tiles of another zoom
    rerender(show({ image: 'a' }));
    expect(shown(container)).toBe(null);
    rerender(show({ image: 'b' }));
    expect(shown(container)).toBe('/small.jpg');
  });

  it('asks for the larger one only when the image is slow', async () => {
    const { container, rerender } = render(show({ image: 'a' }));
    await act(() => vi.advanceTimersByTimeAsync(300));
    rerender(show({ image: 'a', loaded: true }));
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(asked).toEqual([]);
    rerender(show({ image: 'b' }));
    await act(() => vi.advanceTimersByTimeAsync(500));
    expect(asked).toEqual(['/larger.jpg']);
    expect(shown(container)).toBe('/larger.jpg');
  });
});
