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

beforeEach(() => {
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(fakeContext);
});
afterEach(() => {
  vi.restoreAllMocks();
});

describe('whose file the image picked is', () => {
  const MAIN = { id: 'main', label: 'main', color: '#9752fe', textColor: '#fff' };
  const named = props => <ImageViewer
    image={{ url: '/new/out.png', label: 'new', name: 'out.png' }}
    reference={{ url: '/main/out.png', label: 'main', name: 'out.png' }}
    compareWith={[
      { id: 'a', image: '/main/stages/a.png', label: 'stages/a.png', source: MAIN },
      { id: 'b', image: '/main/b.png', label: 'stages/b.png', source: MAIN, unavailable: true },
      { id: 'c', image: '/main/c.png', label: 'stages/c.png', source: MAIN, unavailable: true, loading: true },
    ]}
    {...props}
  />;
  const tags = container => [...container.querySelectorAll('.qiv-label:not(.qiv-label-diff)')].map(tag => tag.textContent);

  it('names the files only when they differ', async () => {
    const { container, rerender } = render(named({ compared: null }));
    await act(async () => {});
    expect(tags(container)).toEqual(['new', 'main']);
    rerender(named({ compared: 'a' }));
    expect(tags(container)).toEqual(['new · out.png', 'main stages/a.png']);
    expect(compareButton().querySelector('.qiv-compare-current').textContent).toBe('main · stages/a.png');
  });

  it('says nothing of the files during a blind test', async () => {
    const { container } = render(named({ compared: 'a', blindTest: { a: 'A' } }));
    await act(async () => {});
    expect(tags(container)).toEqual(['A', 'B']);
  });

  it('shows it next to the image and its reference', async () => {
    const { container } = render(named({ compared: 'a', comparedAs: 'beside' }));
    await act(async () => {});
    expect(tags(container)).toEqual(['new · out.png', 'main · out.png', 'main stages/a.png']);
  });

  it('hides none of the images when there are more than two', async () => {
    const more = [{ url: '/v1/out.png', label: 'v1', name: 'out.png' }];
    const { container } = render(named({ compared: 'a', more, anchor: 1 }));
    await act(async () => {});
    // the anchor's pane comes first in the page, whatever its place: main still is
    expect(tags(container)).toEqual(['main · out.png', 'new · out.png', 'v1 · out.png', 'main stages/a.png']);
    expect(container.querySelector('.qiv-pane .qiv-label [data-icon="alignment-bottom"], .qiv-pane .qiv-label .qiv-label-icon')).toBeTruthy();
  });

  it("says the run doesn't have it, once we know", async () => {
    const { container, rerender } = render(named({ compared: 'c' }));
    await act(async () => {});
    expect(screen.queryByText(/^no /)).toBe(null);
    rerender(named({ compared: 'b' }));
    expect(container.querySelector('.qiv-warning-text').textContent).toContain('no b.png in main');
    expect(tags(container)).toEqual(['new', 'main']);
  });
});

describe('a difference says that it is one, and of what', () => {
  const label = container => container.querySelector('.qiv-label-diff')?.textContent;
  const difference = (layout, props) => viewer({ defaultMode: 'difference', defaultDiff: { method: 'perceptual', layout }, ...props });

  it('alone, where nothing else on the image does', async () => {
    const { container, unmount } = render(difference('alone'));
    await act(async () => {});
    expect(label(container)).toBe('difference new − reference');
    unmount();
    const between = render(difference('between'));
    await act(async () => {});
    expect(label(between.container)).toBe('difference');
  });

  it('alone, with a target', async () => {
    const { container } = render(difference('alone', { defaultCompared: 'input.png', defaultComparedAs: 'target' }));
    await act(async () => {});
    expect(label(container)).toBe('which is further from input.png');
  });

  it("on each image's tile, with more than two: not on the anchor, that shows as it is", async () => {
    const { container } = render(difference('between', { defaultCompared: 'input.png', defaultComparedAs: 'beside' }));
    await act(async () => {});
    const tags = [...container.querySelectorAll('.qiv-label')].map(tag => tag.textContent);
    expect(tags).toHaveLength(3);
    expect(tags.filter(tag => tag.endsWith('difference'))).toHaveLength(2);
    expect(tags[0]).toBe('new');
  });
});

describe('the target of both images', () => {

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

  it('has a way back from the contact sheet on the images, when the app wants one', async () => {
    const onCompactChange = vi.fn();
    const { rerender } = render(viewer({ compact: true }));
    await act(async () => {});
    expect(screen.queryByRole('button', { name: 'Regular view' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Show the toolbar' })).toBeTruthy();
    rerender(viewer({ compact: true, onCompactChange }));
    fireEvent.click(screen.getByRole('button', { name: 'Regular view' }));
    expect(onCompactChange).toHaveBeenCalledWith(false);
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
