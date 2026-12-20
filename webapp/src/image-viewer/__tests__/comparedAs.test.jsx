// An image picked as the target of the image and its reference, e.g. the input they come from
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import OpenSeadragon from 'openseadragon';

import { ImageViewer } from '../ImageViewer';

// OpenSeadragon checks for canvases when it loads: jsdom has none, we fake their 2D context
OpenSeadragon.supportsCanvas = true;
const fakeContext = () => new Proxy({}, {
  get: (target, key) => {
    if (key in target) return target[key];
    if (key === 'getImageData' || key === 'createImageData') return (...args) => {
      const [width, height] = args.length > 2 ? args.slice(2) : args;
      return { data: new Uint8ClampedArray(4 * width * height), width, height };
    };
    if (key === 'measureText') return () => ({ width: 10 });
    return () => {};
  },
  set: (target, key, value) => (target[key] = value, true),
});

const compareWith = [{ id: 'input.png', image: '/input.png', label: 'input.png', group: 'This run' }];
const viewer = props => <ImageViewer image="/new.png" reference="/reference.png" compareWith={compareWith} {...props} />;
const modeIs = name => screen.getByRole('radio', { name }).getAttribute('aria-checked') === 'true';
const compareButton = () => screen.getByText(/^vs$|Compare with/).closest('button');

describe('the target of both images', () => {
  beforeEach(() => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(fakeContext);
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('says it in the toolbar, and in the difference of each image', async () => {
    render(viewer({ defaultCompared: 'input.png', defaultComparedAs: 'target', defaultMode: 'difference', defaultDiff: { method: 'perceptual', layout: 'between' } }));
    await act(async () => {});
    expect(screen.getByText('reference · target input.png')).toBeTruthy();
    expect(compareButton().getAttribute('title')).toMatch(/new and reference are both compared with input.png/);
    // each image less the target, and which is further in the middle
    expect(screen.getAllByText('− input.png').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('which is further')).toBeTruthy();
    expect(screen.getByText('red: new further · blue: closer')).toBeTruthy();
  });

  it('shows the difference once a target is picked', async () => {
    const onComparedChange = vi.fn();
    render(viewer({ defaultComparedAs: 'target', onComparedChange }));
    await act(async () => {});
    expect(modeIs(/^Side by side/)).toBe(true);
    fireEvent.click(compareButton());
    fireEvent.click(await screen.findByRole('option', { name: /input\.png/ }));
    expect(onComparedChange).toHaveBeenLastCalledWith('input.png');
    expect(modeIs(/^Difference/)).toBe(true);
    expect(screen.getByText('reference · target input.png')).toBeTruthy();
  });

  it('switches what the image picked is from the menu', async () => {
    const onComparedAsChange = vi.fn();
    render(viewer({ defaultCompared: 'input.png', onComparedAsChange }));
    await act(async () => {});
    // in the reference's place
    expect(compareButton().querySelector('.qiv-compare-current').textContent).toBe('input.png');
    fireEvent.click(compareButton());
    fireEvent.click(await screen.findByRole('radio', { name: 'As the target of both' }));
    expect(onComparedAsChange).toHaveBeenLastCalledWith('target');
    expect(modeIs(/^Difference/)).toBe(true);
    expect(screen.getByText('reference · target input.png')).toBeTruthy();
  });

  it('is controlled by the app', async () => {
    const { rerender } = render(viewer({ compared: 'input.png', comparedAs: 'image' }));
    await act(async () => {});
    expect(screen.queryByText(/target input\.png/)).toBe(null);
    rerender(viewer({ compared: 'input.png', comparedAs: 'target' }));
    expect(screen.getByText('reference · target input.png')).toBeTruthy();
  });

  it('is what every tile is compared with, with more images, the anchor too', async () => {
    render(viewer({ more: ['/third.png'], defaultCompared: 'input.png', defaultComparedAs: 'target', defaultMode: 'difference' }));
    await act(async () => {});
    expect(screen.getAllByText('− input.png')).toHaveLength(3);
  });

  it('is only the other image without a reference', async () => {
    render(<ImageViewer image="/new.png" compareWith={compareWith} defaultCompared="input.png" defaultComparedAs="target" />);
    await act(async () => {});
    expect(screen.queryByText(/target input\.png/)).toBe(null);
    fireEvent.click(compareButton());
    expect(screen.queryByRole('radio', { name: 'As the target of both' })).toBe(null);
  });
});
