// Copying and saving what the viewer shows: each image, each difference, all of them. What the pictures look like is
// tested in a browser (e2e/images.spec.js): jsdom draws nothing
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';

import { ExportMenu } from '../exportMenu';
import { cssGradient } from '../colormaps';
import { gradientColors, insetOf, shortened } from '../viewPicture';

// a viewer whose panes have an image, or not
const viewer = (id, status = 'ready') => {
  const snapshot = { a: { status }, b: { status } };
  const canvases = { a: Object.assign(document.createElement('canvas'), { id: `${id}-a` }), b: Object.assign(document.createElement('canvas'), { id: `${id}-b` }) };
  return { subscribe: () => () => {}, getSnapshot: () => snapshot, canvas: pane => canvases[pane] };
};
const drawn = [];
const written = [];
const notify = vi.fn();
const close = vi.fn();
const menu = props => <ExportMenu images={[]} differences={[]} all={null} baseName="out" notify={notify} close={close} {...props} />;
const image = (name, controller, extra) => ({ key: name, name, color: '#123456', controller, pane: 'a', ...extra });
const click = async element => {
  await act(async () => { fireEvent.click(element); });
};

beforeEach(() => {
  drawn.length = written.length = 0;
  notify.mockClear();
  close.mockClear();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(() => ({ drawImage: source => drawn.push(source.id) }));
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(callback => callback(new Blob(['png'], { type: 'image/png' })));
  vi.stubGlobal('ClipboardItem', class { constructor(items) { this.items = items; } });
  vi.stubGlobal('navigator', Object.assign(Object.create(navigator), { clipboard: { write: async items => {
    await items[0].items['image/png'];
    written.push(items[0]);
  } } }));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('more than two images', () => {
  const images = ['new', 'main', 'v1', 'v2'].map(name => image(name, viewer(name), { href: `/${name}.png` }));

  it('copies any of them, from its own viewer', async () => {
    render(menu({ rows: true, images }));
    for (const name of ['new', 'main', 'v1', 'v2']) await click(screen.getByRole('button', { name: `Copy the ${name} image` }));
    expect(drawn).toEqual(['new-a', 'main-a', 'v1-a', 'v2-a']);
    expect(written).toHaveLength(4);
    expect(notify).toHaveBeenLastCalledWith('Copied the v2 image');
    expect(screen.getByRole('link', { name: 'Open the v2 file' }).getAttribute('href')).toBe('/v2.png');
  });

  it('copies each difference', async () => {
    const difference = Object.assign(document.createElement('canvas'), { id: 'difference' });
    render(menu({ rows: true, images, differences: [{ ...image('new − v1', images[2].controller), canvas: () => difference }] }));
    await click(screen.getByRole('button', { name: 'Copy the difference new − v1' }));
    expect(drawn).toEqual(['difference']);
    expect(notify).toHaveBeenLastCalledWith('Copied the difference new − v1');
  });

  it("can't copy an image that isn't there yet", () => {
    render(menu({ rows: true, images: [image('v1', viewer('v1', 'loading')), image('v2', null)] }));
    for (const button of screen.getAllByRole('button')) expect(button.disabled).toBe(true);
  });

  it('copies all of them as one picture', async () => {
    const draw = vi.fn(() => document.createElement('canvas'));
    render(menu({ rows: true, images, all: { text: 'all, as shown', draw } }));
    await click(screen.getByRole('menuitem', { name: 'Copy all, as shown' }));
    expect(draw).toHaveBeenCalledTimes(1);
    expect(written).toHaveLength(1);
    expect(close).toHaveBeenCalled();
  });
});

it('with two images, copies the pane of each', async () => {
  const controller = viewer('both');
  render(menu({ images: [image('new', controller), image('main', controller, { pane: 'b' })] }));
  await click(screen.getByRole('menuitem', { name: 'Copy the main image' }));
  expect(drawn).toEqual(['both-b']);
});

it('says why it could not copy or save', async () => {
  HTMLCanvasElement.prototype.toBlob.mockImplementation(() => { throw new Error('tainted'); });
  render(menu({ images: [image('new', viewer('new'))] }));
  await click(screen.getByRole('menuitem', { name: 'Copy the new image' }));
  expect(notify).toHaveBeenLastCalledWith("Can't copy the new image: tainted");
  await click(screen.getByRole('menuitem', { name: 'Save the new view (PNG)' }));
  expect(notify).toHaveBeenLastCalledWith("Can't save the new view: tainted");
});

it('reads the clip of a wipe, however the browser writes it', () => {
  expect(insetOf('inset(0px 0px 0px 120.5px)')).toEqual({ top: 0, right: 0, bottom: 0, left: 120.5 });
  expect(insetOf('inset(0px 4px)')).toEqual({ top: 0, right: 4, bottom: 0, left: 4 });
  expect(insetOf('none')).toBe(null);
});

it("reads the colors of a legend's bar", () => {
  const colors = gradientColors(cssGradient('viridis', { stops: 4 }));
  expect(colors).toHaveLength(5);
  expect(new Set(colors).size).toBe(5);
  expect(gradientColors('none')).toEqual([]);
});

it("shortens the text that doesn't fit", () => {
  const measure = text => 10 * text.length;
  expect(shortened('Perceptual', 100, measure)).toBe('Perceptual');
  expect(shortened('Perceptual', 60, measure)).toBe('Perce…');
});
