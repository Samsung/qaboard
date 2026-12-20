// The difference of images whose values the display doesn't show as they are: a gray raw image and an RGB one, 16 bits
import { describe, it, expect, vi } from 'vitest';
import { render, screen } from '@testing-library/react';

import { DiffLegend, Readout } from '../panels';
import { PixelTiles } from '../pixelTiles';

const gray = { iiif: '/iiif/2/raw', file: 'raw.tiff' };
const rgb = { iiif: '/iiif/2/rgb', file: 'rgb.png' };
const size = { width: 100, height: 50 };

// A 16-bit gray image of 0, and a 16-bit RGB one of 0 0 3: shown in 8 bits, both are black
const tilesOf = () => {
  const tiles = new PixelTiles();
  tiles.setGetPixels(vi.fn(async (image, { w, h }) => image === gray
    ? { data: new Uint16Array(w * h), width: w, height: h, channels: 1, mode: 'I;16' }
    : { data: Uint16Array.from({ length: w * h * 3 }, (_, i) => i % 3 === 2 ? 3 : 0), width: w, height: h, channels: 3, mode: 'RGB;16' }));
  return tiles;
};

// the pointer on a pixel: the same object each time, like the viewer's store
const pointer = { point: { x: 0.5, y: 0.25 } };
const controller = {
  subscribePointer: () => () => {},
  getPointer: () => pointer,
  onDraw: () => () => {},
  imagePixel: () => ({ x: 12, y: 34 }),
  displayPixel: () => [0, 0, 0, 255],
  unpin: vi.fn(),
};

describe('the difference of images with other channels', () => {
  it('compares the gray values with each color channel', async () => {
    render(<Readout
      controller={controller} tiles={tilesOf()} images={{ a: gray, b: rgb }} comparing names={{ a: 'new', b: 'reference' }}
      order={['a', 'b']} diff={{ method: 'exact' }} base={10} onToggleBase={() => {}} sizes={{ a: size, b: size }}
    />);
    expect(await screen.findByText('0 0 −3')).toBeTruthy();
    expect(screen.getByText('(1 vs 3 channels)')).toBeTruthy();
  });

  it("says the 8-bit display doesn't show small changes of 16-bit images", async () => {
    render(<DiffLegend diff={{ method: 'exact' }} tiles={tilesOf()} compared={[{ image: gray, size, name: 'new' }, { image: rgb, size, name: 'reference' }]} />);
    const warning = await screen.findByText('8-bit display');
    expect(warning.closest('[title]').getAttribute('title')).toMatch(/new \(I;16\) and reference \(RGB;16\) have more/);
  });

  it('says nothing for 8-bit images, or without the image values', async () => {
    const tiles = new PixelTiles();
    const getPixels = vi.fn(async (_, { w, h }) => ({ data: new Uint8Array(w * h * 3), width: w, height: h, channels: 3, mode: 'RGB' }));
    tiles.setGetPixels(getPixels);
    const { unmount } = render(<DiffLegend diff={{ method: 'exact' }} tiles={tiles} compared={[{ image: rgb, size, name: 'new' }]} />);
    await vi.waitFor(() => expect(tiles.info(rgb)).not.toBe(null));
    expect(screen.queryByText('8-bit display')).toBe(null);
    unmount();
    render(<DiffLegend diff={{ method: 'exact' }} />);
    expect(screen.getByText('Any change')).toBeTruthy();
    expect(screen.queryByText('8-bit display')).toBe(null);
  });
});
