import { describe, it, expect } from 'vitest';

import { asked_file, asked_images } from '../askedView';
import { INPUT } from '../compareWith';
import { diffTileParams } from '../QaboardImageViewer';
import { normalizeDiff } from '../../../image-viewer/metrics';
import { run_view } from '../../runView';

describe("what a run asks of its images (view.images)", () => {
  it('reads the mode and the analysis panel', () => {
    expect(asked_images({ mode: 'difference', analysis: 'profiles' })).toMatchObject({ mode: 'difference', analysis: 'profiles' });
    expect(asked_images({ mode: 'sideways', analysis: 3 })).toMatchObject({ mode: undefined, analysis: undefined });
    expect(asked_images(null)).toEqual({});
  });

  it('reads what to compare with: a target wins', () => {
    expect(asked_images({ compare: 'gt/{name}' })).toMatchObject({ file: 'gt/{name}', as: 'image' });
    expect(asked_images({ target: 'input' })).toMatchObject({ file: 'input', as: 'target' });
    expect(asked_images({ compare: 'gt/{name}', target: 'input' })).toMatchObject({ file: 'input', as: 'target' });
    // not names of files
    expect(asked_images({ compare: 'gt/{name}', target: '' })).toMatchObject({ file: 'gt/{name}', as: 'image' });
    for (const value of [true, 3, ['a.png'], { path: 'a.png' }, '  ']) {
      expect(asked_images({ compare: value })).not.toHaveProperty('file');
      expect(asked_images({ target: value })).not.toHaveProperty('as');
    }
  });

  it("names the run's input, or a file from the shown image's name", () => {
    expect(asked_file('input', 'out/0001.png', true)).toBe(INPUT);
    // an input the server doesn't read: a file the run doesn't have, the viewer says so
    expect(asked_file('input', 'out/0001.png', false)).toBe('input');
    expect(asked_file('gt/{name}', 'out/0001.png')).toBe('gt/0001.png');
    expect(asked_file('{dir}/{stem}_gt.tiff', 'out/night/0001.png')).toBe('out/night/0001_gt.tiff');
    expect(asked_file('{dir}/{stem}_gt.tiff', '0001.png')).toBe('0001_gt.tiff');
    expect(asked_file('./reference.png', 'out/0001.png')).toBe('reference.png');
    expect(asked_file('/gt//{name}', 'a.b.png')).toBe('gt/a.b.png');
    // the image itself: nothing to compare with
    expect(asked_file('{dir}/{name}', 'out/0001.png')).toBeNull();
    expect(asked_file('gt/{name}', 'gt/0001.png')).toBeNull();
    expect(asked_file(undefined, 'out/0001.png')).toBeNull();
    expect(asked_file(['gt/a.png'], 'out/0001.png')).toBeNull();
  });

  it("reads the difference's settings, and ignores what it doesn't know", () => {
    const diff = { method: 'deltaE', max: 3, scale: 'log', aggregation: 'rms' };
    expect(asked_images({ diff }).diff).toEqual(diff);
    expect(normalizeDiff(asked_images({ diff }).diff)).toEqual(diff);
    expect(asked_images({ diff: { method: 'absolute', gain: 8, aggregation: 'mean', layout: 'between', color: 'red' } }).diff)
      .toEqual({ method: 'absolute', gain: 8, aggregation: 'mean' });
    expect(asked_images({ diff: { method: 'psnr', gain: -1, max: '3', scale: 'cubic', aggregation: 'median' } }).diff).toBeUndefined();
    expect(asked_images({ diff: { method: 'toString', aggregation: 'constructor' } }).diff).toBeUndefined();
    for (const value of ['deltaE', ['deltaE'], 3, null]) expect(asked_images({ diff: value }).diff).toBeUndefined();
    // the scale alone: the default method, on a log scale
    expect(normalizeDiff(asked_images({ diff: { scale: 'log' } }).diff)).toEqual({ method: 'perceptual', max: expect.any(Number), scale: 'log' });
    // a setting of another method is dropped by the viewer
    expect(normalizeDiff(asked_images({ diff: { method: 'exact', max: 3, scale: 'log' } }).diff)).toEqual({ method: 'exact' });
  });

  it('reads the sets of annotations, or none', () => {
    const asked = annotations => asked_images({ annotations }).annotations;
    expect(asked(false)).toBe(false);
    // a text is short for a mapping
    expect(asked(['noise/flat-areas', { set: 'review' }])).toEqual([{ set: 'noise/flat-areas' }, { set: 'review' }]);
    // what a newer version may know: the other entries still show
    expect(asked([{ type: 'mask', path: 'mask.png' }, { set: 'review', opacity: 0.5 }, 3, null, ' '])).toEqual([{ set: 'review' }]);
    // nothing we know: as if the run said nothing
    for (const value of [undefined, null, true, 'review', { set: 'review' }, [], [{ type: 'mask' }]]) expect(asked(value)).toBeUndefined();
    // the last hint wins, like the other keys
    const images = run_view({ test_input_metadata: { view: { images: { annotations: false, mode: 'wipe' } } }, configurations: [{ view: { images: { annotations: ['review'] } } }] }).images;
    expect(asked_images(images)).toMatchObject({ mode: 'wipe', annotations: [{ set: 'review' }] });
  });

  it('answers the same object for a run, so the viewer keeps its settings', () => {
    const run = { configurations: ['base', { view: { images: { mode: 'difference', target: 'input', diff: { method: 'deltaE', max: 3, scale: 'log' } } } }] };
    const asked = asked_images(run_view(run).images);
    expect(asked).toEqual({ mode: 'difference', analysis: undefined, file: 'input', as: 'target', diff: { method: 'deltaE', max: 3, scale: 'log' } });
    expect(asked_images(run_view(run).images)).toBe(asked);
  });
});

describe('the tiles of differences asked to the server', () => {
  const image = { file: '/s/a/new.png' }, other = { file: '/s/a/ref.png' };
  it("asks for an aggregation only when it isn't the largest, which every server answers", () => {
    expect(diffTileParams(image, other, { scale: 4, x: 1, y: 2, aggregation: 'max' }))
      .toEqual({ image_url: '/s/a/new.png', image_url_ref: '/s/a/ref.png', scale: 4, x: 1, y: 2 });
    expect(diffTileParams(image, other, { scale: 4, x: 1, y: 2 })).not.toHaveProperty('aggregation');
    expect(diffTileParams(image, other, { scale: 4, x: 1, y: 2, aggregation: 'rms' })).toMatchObject({ scale: 4, aggregation: 'rms' });
  });
});
