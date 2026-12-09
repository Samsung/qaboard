import { describe, it, expect } from 'vitest';

import { closeness, comparedFor, compareCandidates, pickCompared, runInput } from '../compareWith';
import { run_image_urls } from '../utils';

const manifest = paths => Object.fromEntries(paths.map(path => [path, { st_size: 1 }]));

describe('the images to compare with', () => {
  it("lists the run's other images, the likeliest first", () => {
    const candidates = compareCandidates('out/0001.png', manifest([
      'out/0001.png', 'out/0002.png', 'out/0001_gt.png', 'gt/0001.png', 'debug/zz.png', 'metrics.json', 'log.txt',
    ]));
    expect(candidates.map(({ path, suggested }) => [path, suggested])).toEqual([
      ['gt/0001.png', true],
      ['out/0001_gt.png', true],
      ['out/0002.png', true],
      ['debug/zz.png', false],
    ]);
    expect(candidates[0].reason).toBe('Same name, in gt/');
  });

  it("doesn't list the TIFF shown for a PNG", () => {
    const paths = compareCandidates('a.png', manifest(['a.png', 'a.tiff', 'b.png', 'b.tiff', 'c.tiff'])).map(({ path }) => path);
    expect(paths).toEqual(['b.png', 'c.tiff']);
  });

  it("lists the formats the site's image servers open", () => {
    const files = manifest(['a.png', 'frame.yuv', 'frame.RAW12', 'notes.txt']);
    expect(compareCandidates('a.png', files).map(({ path }) => path)).toEqual([]);
    const servers = { default: '/iiif/2/', 'yuv, raw12': '/iiif/cde/' };
    expect(compareCandidates('a.png', files, servers).map(({ path }) => path)).toEqual(['frame.RAW12', 'frame.yuv']);
  });

  it('sorts the others like people do', () => {
    const paths = compareCandidates('x/a.png', manifest(['x/a.png', 'y/frame10.png', 'y/frame2.png'])).map(({ path }) => path);
    expect(paths).toEqual(['y/frame2.png', 'y/frame10.png']);
  });

  it('only suggests images with a reason', () => {
    expect(closeness('out/a.png', 'other/b.png').score).toBe(0);
    expect(closeness('out/frame.png', 'out/frame_gt.png').score).toBeGreaterThan(closeness('out/frame.png', 'out/frame_x.png').score);
    expect(compareCandidates('a.png', undefined)).toEqual([]);
  });
});

describe("the run's input", () => {
  const run = (test_input_database, test_input_path) => ({ test_input_database, test_input_path });

  it('is shown from its folder, like a run\'s file', () => {
    const input = runInput(run('/mnt/data/', 'night/IMG 0042.png'));
    expect(input).toEqual({ file: '/mnt/data/night/IMG 0042.png', dir_url: '/s/mnt/data/night', name: 'IMG 0042.png' });
    const urls = run_image_urls(input.dir_url, input.name);
    expect(urls.iiif).toBe('/iiif/2/mnt%2Fdata%2Fnight%2FIMG%200042.png');
    expect(urls.url).toBe('/s/mnt/data/night/IMG%200042.png');
    expect(urls.file).toBe('/s/mnt/data/night/IMG 0042.png');
  });

  it("is offered when it's an image the server can read", () => {
    // in the project's repository: the server doesn't read it
    expect(runInput(run('tests/data', 'a.png'))).toBeNull();
    expect(runInput(run('.', '/mnt/data/a.png'))).toBeNull();
    // not an image: a video, a folder of frames, a text file...
    expect(runInput(run('/mnt/data', 'clip.mp4'))).toBeNull();
    expect(runInput(run('/mnt/data', 'sequence_12'))).toBeNull();
    expect(runInput(run('/mnt/data', ''))).toBeNull();
    expect(runInput(undefined)).toBeNull();
    // formats the site's image servers open
    expect(runInput(run('/mnt/data', 'frame.raw12'))).toBeNull();
    expect(runInput(run('/mnt/data', 'frame.raw12'), { default: '/iiif/2/', raw12: '/iiif/cde/' })?.name).toBe('frame.raw12');
  });
});

describe('what the runs compare with', () => {
  it('is the same file for every run, or one run picks alone', () => {
    let entry = pickCompared(undefined, 1, 'gt/a.png', 'all');
    expect(comparedFor(entry, 1)).toEqual({ compared: 'gt/a.png', alone: false });
    expect(comparedFor(entry, 2)).toEqual({ compared: 'gt/a.png', alone: false });
    // a spot check: run 2 goes back to its reference, the others don't
    entry = pickCompared(entry, 2, null, 'run');
    expect(comparedFor(entry, 2)).toEqual({ compared: null, alone: true });
    expect(comparedFor(entry, 1)).toEqual({ compared: 'gt/a.png', alone: false });
    // picking for all the runs again undoes it
    entry = pickCompared(entry, 1, 'input.png', 'all');
    expect(comparedFor(entry, 2)).toEqual({ compared: 'input.png', alone: false });
    expect(comparedFor(undefined, 1)).toEqual({ compared: null, alone: false });
  });

  it('is for the page it was picked on', () => {
    let entry = pickCompared(undefined, 1, 'gt/a.png', 'run', '/p/commit/a 7');
    expect(comparedFor(entry, 1, '/p/commit/a 7')).toEqual({ compared: 'gt/a.png', alone: true });
    // another commit or batch: back to the reference
    expect(comparedFor(entry, 1, '/p/commit/b 8')).toEqual({ compared: null, alone: false });
    // picks there start over, they don't keep the other page's
    entry = pickCompared(entry, 2, 'input.png', 'run', '/p/commit/b 8');
    expect(comparedFor(entry, 1, '/p/commit/b 8')).toEqual({ compared: null, alone: false });
    expect(comparedFor(entry, 2, '/p/commit/b 8')).toEqual({ compared: 'input.png', alone: true });
  });
});
