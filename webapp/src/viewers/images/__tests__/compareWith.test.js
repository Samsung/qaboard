import { describe, it, expect } from 'vitest';

import {
  closeness, compareCandidates, comparedChoice, comparedFor, INPUT, INPUT_NOT_READ, inputChoice, inputNotRead,
  notReadCandidate, parse_reference_file, pickCompared, pickComparedAs, REFERENCE, reference_file, resolve_reference_file, runInput, useComparedStore,
} from '../compareWith';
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
    expect(urls.file).toBe('/s/mnt/data/night/IMG%200042.png');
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

describe("inputs QA-Board can't read", () => {
  const run = (database, path) => ({ test_input_database: database, test_input_path: path });
  const buckets = ['s3://team-datasets/camera/'];

  it('reads inputs in the buckets the project connected for them', () => {
    const input = runInput(run('s3://team-datasets/camera', 'night/IMG 0042.png'), undefined, undefined, { buckets });
    expect(input).toEqual({
      file: '/qaboard-bucket-inputs/team-datasets/camera/night/IMG 0042.png',
      dir_url: '/s/qaboard-bucket-inputs/team-datasets/camera/night',
      name: 'IMG 0042.png',
    });
    expect(inputNotRead(run('s3://team-datasets/camera', 'night/a.png'), undefined, undefined, { buckets })).toBeNull();
    // only under the folder that is connected: a neighbour that starts alike isn't
    expect(runInput(run('s3://team-datasets/camera-private', 'a.png'), undefined, undefined, { buckets })).toBeNull();
    expect(runInput(run('s3://team-datasets/camera', 'a.png'))).toBeNull();
  });

  it("says that a bucket isn't connected, once it knows", () => {
    const output = run('s3://other/sets', 'a.png');
    expect(inputNotRead(output, undefined, undefined, { buckets }).detail).toMatch(/bucket isn’t connected/);
    expect(inputNotRead(output, undefined, undefined, { buckets: [] }).title).toMatch(/Admin → Storage/);
    // while the buckets aren't known (loading, the server didn't answer): nothing is claimed
    expect(inputNotRead(output, undefined, undefined, { buckets: undefined })).toBeNull();
    expect(inputChoice(output, undefined, undefined, { buckets: undefined })).toEqual({ input: null, not_read: null });
  });

  it("says that an input is only on the machines that run, on servers that don't read their folders", () => {
    const output = run('/mnt/data', 'a.png');
    expect(inputNotRead(output, undefined, undefined, { reads_folders: true })).toBeNull();
    const not_read = inputNotRead(output, undefined, undefined, { reads_folders: false });
    expect(not_read.detail).toMatch(/on the machines that run/);
    expect(not_read.title).toMatch(/s3:\/\/bucket\/folder/);
    expect(inputChoice(output, undefined, undefined, { reads_folders: false })).toEqual({ input: null, not_read });
    expect(inputChoice(output, undefined, undefined, { reads_folders: true }).input.file).toBe('/mnt/data/a.png');
    // nothing to say: not an image, no input, an input in the repository
    for (const other of [run('/mnt/data', 'clip.mp4'), run('/mnt/data', ''), run('tests/data', 'a.png'), undefined])
      expect(inputNotRead(other, undefined, undefined, { reads_folders: false })).toBeNull();
  });

  it('lists it in the menu as a line that can’t be picked', () => {
    expect(notReadCandidate(null)).toEqual([]);
    expect(notReadCandidate({ detail: 'why', title: 'what to do' })).toEqual([
      { id: INPUT_NOT_READ, label: 'input', group: 'Suggested', unavailable: true, detail: 'why', title: 'what to do' },
    ]);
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

  it('keeps the role of what is picked: in the place of the reference, or the target of both', () => {
    let entry = pickCompared(undefined, 1, 'gt/a.png', 'all', 'page');
    expect(comparedChoice(entry, 1, 'page')).toEqual({ compared: 'gt/a.png', as: 'image', alone: false, from_run: false });
    entry = pickComparedAs(entry, 1, 'target', 'all', 'page');
    expect(comparedChoice(entry, 2, 'page')).toMatchObject({ compared: 'gt/a.png', as: 'target' });
    // one run alone, the others keep theirs
    entry = pickComparedAs(entry, 2, 'image', 'run', 'page');
    expect(comparedChoice(entry, 2, 'page')).toMatchObject({ compared: 'gt/a.png', as: 'image' });
    expect(comparedChoice(entry, 1, 'page')).toMatchObject({ compared: 'gt/a.png', as: 'target' });
    // another file keeps the role, for all the runs again
    entry = pickCompared(entry, 1, 'input.png', 'all', 'page');
    expect(comparedChoice(entry, 1, 'page')).toMatchObject({ compared: 'input.png', as: 'target' });
    entry = pickComparedAs(entry, 1, 'target', 'all', 'page');
    expect(comparedChoice(entry, 2, 'page')).toMatchObject({ as: 'target' });
    // like the pick, the role is for its page
    expect(comparedChoice(entry, 1, 'other page')).toEqual({ compared: null, as: 'image', alone: false, from_run: false });
    // the videos, which have no target, read the same picks
    expect(comparedFor(entry, 1, 'page')).toEqual({ compared: 'input.png', alone: false });
  });

  it("starts from what the run asks for, until people pick", () => {
    const asked = { file: 'gt/a.png', as: 'target' };
    expect(comparedChoice(undefined, 1, 'page', asked)).toEqual({ compared: 'gt/a.png', as: 'target', alone: false, from_run: true });
    expect(comparedChoice(undefined, 1, 'page', { file: 'gt/a.png', as: 'image' })).toMatchObject({ compared: 'gt/a.png', as: 'image', from_run: true });
    expect(comparedChoice(undefined, 1, 'page', { file: null, as: 'target' })).toMatchObject({ compared: null, from_run: false });
    // the role alone: the run's file stays
    let entry = pickComparedAs(undefined, 1, 'image', 'all', 'page');
    expect(comparedChoice(entry, 1, 'page', asked)).toMatchObject({ compared: 'gt/a.png', as: 'image', from_run: true });
    // a pick wins, the reference too
    entry = pickCompared(undefined, 1, null, 'all', 'page');
    expect(comparedChoice(entry, 1, 'page', asked)).toEqual({ compared: null, as: 'target', alone: false, from_run: false });
    entry = pickCompared(undefined, 1, 'other.png', 'all', 'page');
    expect(comparedChoice(entry, 2, 'page', asked)).toMatchObject({ compared: 'other.png', as: 'target', from_run: false });
    // one run picked alone: the others keep what they ask for
    entry = pickCompared(undefined, 2, null, 'run', 'page');
    expect(comparedChoice(entry, 2, 'page', asked)).toMatchObject({ compared: null, alone: true, from_run: false });
    expect(comparedChoice(entry, 1, 'page', asked)).toMatchObject({ compared: 'gt/a.png', alone: false, from_run: true });
    expect(comparedFor(entry, 1, 'page')).toEqual({ compared: null, alone: false });
    // on another page, the run's ask again
    expect(comparedChoice(pickCompared(undefined, 1, null, 'all', 'page'), 1, 'other page', asked)).toMatchObject({ compared: 'gt/a.png', from_run: true });
  });

  it("names a reference's files by the reference, not by its run", () => {
    const id = reference_file('group/repo/abc/default/', 'stages/a.png');
    expect(parse_reference_file(id)).toEqual({ side: 'group/repo/abc/default/', path: 'stages/a.png' });
    for (const own of [null, INPUT, 'stages/a.png']) expect(parse_reference_file(own)).toBe(null);
  });

  it('keeps the file picked when users show one reference or several', () => {
    const picked = reference_file(REFERENCE, 'a.png');
    // several: the one that was compared
    expect(resolve_reference_file(picked, ['v1', 'main'], 'main')).toBe(reference_file('main', 'a.png'));
    expect(resolve_reference_file(reference_file('v1', 'a.png'), ['v1', 'main'], 'main')).toBe(reference_file('v1', 'a.png'));
    // one at a time: the one shown
    expect(resolve_reference_file(reference_file('v1', 'a.png'), [REFERENCE], REFERENCE)).toBe(picked);
    // hidden since: the viewer doesn't show another one's
    expect(resolve_reference_file(reference_file('v2', 'a.png'), ['v1', 'main'], 'main')).toBe(reference_file('v2', 'a.png'));
    for (const own of [null, INPUT, 'a.png']) expect(resolve_reference_file(own, ['main'], 'main')).toBe(own);
  });

  it('is shared by the viewers of a path, through the store', () => {
    const { set, setAs, setScope } = useComparedStore.getState();
    set('out/a.png', 1, 'gt/a.png', 'page');
    setAs('out/a.png', 1, 'target', 'page');
    setScope('run');
    setAs('out/a.png', 2, 'image', 'page');
    const entry = useComparedStore.getState().by_path['out/a.png'];
    expect(comparedChoice(entry, 1, 'page')).toMatchObject({ compared: 'gt/a.png', as: 'target' });
    expect(comparedChoice(entry, 2, 'page')).toMatchObject({ compared: 'gt/a.png', as: 'image' });
  });
});
