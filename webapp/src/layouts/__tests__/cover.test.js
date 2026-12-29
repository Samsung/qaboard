// The image that stands for each run in Tiles and Rows: the same for all of them
import { cover_facts, cover_sources, covers_of, file_in, has_covers, max_full_size, needs_facts, rank_covers, sample_of } from '../cover';

const project = views => ({ outputs: { visualizations: views.map(([name, path, rest]) => ({ name, path, ...rest })) } });
let nb = 0;
const files = (names, st_size = 5000) => Object.fromEntries(names.map(name => [name, { md5: `${name}-${nb++}`, st_size }]));
const run = rest => ({ id: 1, output_dir_url: '/s/out/1', data: {}, ...rest });
const path_of = (config, manifest, { facts, controls, output = run() } = {}) => rank_covers(covers_of({ output, manifest, config, controls }).covers, facts)[0]?.path ?? null;
// runs: [[manifest, the reference's]]
const facts_of = (config, runs, output = run()) => cover_facts(runs.map(([manifest, manifest_ref]) => ({ ...covers_of({ output, manifest, config }), manifest, manifest_ref })));

describe('projects', () => {
  test('image quality: the output, not the stages before it', () => {
    const config = project([['ISP stage (1 raw, 2 demosaic, 3 tone map)', 'stages/:stage.jpg'], ['Output', 'out.png'], ['MTF', 'mtf.plotly.json']]);
    const manifest = files(['out.png', 'stages/1.jpg', 'stages/2.jpg', 'stages/3.jpg', 'mtf.plotly.json']);
    expect(path_of(config, manifest)).toBe('out.png');
    // tests that only have the stages: the last one
    expect(path_of(config, files(['stages/1.jpg', 'stages/2.jpg', 'stages/3.jpg']))).toBe('stages/3.jpg');
  });

  test('detection: the boxes on the photo, whatever comes first', () => {
    const config = project([['Input', 'input.jpg'], ['Ground truth', 'gt.jpg'], ['Mask', 'mask.png'], ['Detections', 'boxes.jpg'], ['Precision-recall curve', 'pr.png']]);
    const all = ['input.jpg', 'gt.jpg', 'mask.png', 'boxes.jpg', 'pr.png'];
    expect(path_of(config, files(all))).toBe('boxes.jpg');
    expect(path_of(config, files(all.filter(name => name !== 'boxes.jpg')))).toBe('mask.png');
    expect(path_of(config, files(['gt.jpg', 'pr.png']))).toBe('gt.jpg');
  });

  test('segmentation: nothing says it is given but its files, the same as the reference while the others change', () => {
    const config = project([['Photo', 'photo.jpg'], ['Contours', 'contours.jpg']]);
    const photo = files(['photo.jpg']);
    const runs = [1, 2, 3].map(() => [{ ...photo, ...files(['contours.jpg']) }, { ...photo, ...files(['contours.jpg']) }]);
    expect(path_of(config, runs[0][0])).toBe('photo.jpg');
    expect(path_of(config, runs[0][0], { facts: facts_of(config, runs) })).toBe('contours.jpg');
    // nothing changed in these runs: that says nothing about the photo
    const same = runs.map(([manifest]) => [manifest, manifest]);
    expect(path_of(config, runs[0][0], { facts: facts_of(config, same) })).toBe('photo.jpg');
  });

  test("among images whose names say as much, the first in people's order; an input they moved up isn't one", () => {
    const config = project([['Input', 'input.jpg'], ['Left', 'left.png'], ['Right', 'right.png']]);
    const manifest = files(['input.jpg', 'left.png', 'right.png']);
    const first = views_order => rank_covers(covers_of({ output: run(), manifest, config, views_order }).covers)[0].path;
    expect(first(undefined)).toBe('left.png');
    expect(first(['Input', 'Right', 'Left'])).toBe('right.png');
  });

  test('videos: a frame that shows something, else the video', () => {
    const config = project([['Clip', 'clip.mp4'], ['Frames', 'frames/:frame.png']]);
    const manifest = { ...files(['clip.mp4', 'frames/001.png', 'frames/002.png', 'frames/003.png', 'frames/004.png']), ...files(['frames/000.png', 'frames/005.png'], 100) };
    expect(path_of(config, manifest)).toBe('frames/002.png');
    expect(covers_of({ output: run(), config, manifest: files(['clip.mp4']) }).covers).toMatchObject([{ path: 'clip.mp4', kind: 'video' }]);
  });

  test('logged media: the last samples, not the inputs', () => {
    const output = run({ data: { sdk: '1' } });
    const manifest = files(['media.jsonl', 'media/train/inputs/0_0.png', 'media/val/samples/0_0.png', 'media/val/samples/100_0.png', 'media/val/samples/100_1.png', 'media/tts/100_0.wav']);
    expect(path_of(project([]), manifest, { output })).toBe('media/val/samples/100_0.png');
    expect(path_of(project([]), manifest, { output, controls: { media_step: 50 } })).toBe('media/val/samples/0_0.png');
    expect(path_of(project([]), manifest, { output, controls: { show: { 'Logged media': false } } })).toBeNull();
  });

  test('files sent without any visualization declared: by their names', () => {
    const output = run({ data: { sdk: '1' } });
    expect(path_of(project([]), files(['debug.png', 'gt.png', 'input.png', 'mask.png', 'output.png']), { output })).toBe('output.png');
  });

  test('a file per name: the same name in all runs', () => {
    const config = project([['Images', ':image.png']]);
    expect(path_of(config, files(['gt.png', 'input.png', 'output.png']))).toBe('output.png');
    expect(path_of(config, files(['a.png', 'output.png']), { controls: { dynamic_options: { image: ['a'] } } })).toBe('a.png');
  });

  test('one image', () => {
    const config = project([['Report', 'report.txt'], ['Photo', 'photo.png']]);
    expect(path_of(config, files(['report.txt', 'photo.png']))).toBe('photo.png');
    expect(path_of(config, files(['report.txt']))).toBeNull();
    expect(needs_facts(config, [run()])).toBe(false);
    expect(has_covers(config)).toBe(true);
    expect(has_covers(project([['Report', 'report.txt']]))).toBe(false);
  });
});

test('`cover: true` decides, even hidden from the cards', () => {
  const config = project([['Output', 'out.png'], ['Difference', 'diff.png', { cover: true, default_hidden: true }]]);
  const manifest = files(['out.png', 'diff.png']);
  expect(path_of(config, manifest)).toBe('diff.png');
  expect(path_of(config, files(['out.png']))).toBe('out.png');
  expect(needs_facts(config, [run()])).toBe(false);
});

test('only what the cards show', () => {
  const config = project([['Noise', 'noise.png', { default_hidden: true }], ['Photo', 'photo.png']]);
  const manifest = files(['noise.png', 'photo.png']);
  expect(path_of(config, manifest)).toBe('photo.png');
  expect(path_of(config, manifest, { controls: { show: { Noise: true } } })).toBe('noise.png');
  expect(path_of(config, manifest, { controls: { show: { Photo: false, Noise: true } } })).toBe('noise.png');
});

test('what most runs have comes before what a few have', () => {
  const config = project([['Zoom', 'zoom.png'], ['Photo', 'photo.png']]);
  const both = files(['zoom.png', 'photo.png']), one = files(['photo.png']);
  const facts = facts_of(config, [[both], [one], [one]]);
  expect([both, one].map(manifest => path_of(config, manifest, { facts }))).toEqual(['photo.png', 'photo.png']);
  expect(path_of(config, both, { facts: facts_of(config, [[both], [both], [one]]) })).toBe('zoom.png');
});

test('the options chosen for the page, or the closest the run has', () => {
  const config = project([['Frames', 'frame_:frame.png']]);
  const manifest = files(['frame_1.png', 'frame_2.png', 'frame_3.png']);
  const at = frame => path_of(config, manifest, { controls: { dynamic_options: { frame: [frame] } } });
  expect([at('1'), at('3'), at('9')]).toEqual(['frame_1.png', 'frame_3.png', 'frame_3.png']);
});

test('the runs that decide are spread over the batch, half of them changed, whatever the order of the page', () => {
  const outputs = Array.from({ length: 40 }, (_, id) => run({ id, is_failed: id === 1, is_pending: id === 2 }));
  const attention = Object.fromEntries(outputs.map(({ id }) => [id, { kind: id >= 30 ? 'regressed' : 'same' }]));
  const ids = sample_of(outputs, attention).map(({ id }) => id);
  expect(ids).toHaveLength(6);
  expect(ids.filter(id => id >= 30)).toHaveLength(3);
  expect(sample_of(outputs.toReversed(), attention).map(({ id }) => id)).toEqual(ids);
  expect(sample_of(outputs, {})).toHaveLength(6);
  expect(sample_of(outputs.slice(0, 4), attention).map(({ id }) => id)).toEqual([0, 3]);
});

test('runs that saved another format are found, like in the cards', () => {
  const file = { md5: 'a', st_size: 10 };
  expect(file_in({ 'a.tiff': file }, 'a.png')).toBe('a.tiff');
  expect(file_in({ 'a.bmp': file }, 'a.png')).toBeNull();
  expect(file_in({ 'a.bmp': file }, 'a.png', 'reference')).toBe('a.bmp');
  expect(file_in(undefined, 'a.png')).toBeNull();
});

test('the image server makes it small; else the file itself, unless it is large', () => {
  const urls = size => cover_sources({ output: run(), path: 'photo.png' }, { 'photo.png': { md5: 'a', st_size: size } }, undefined, 360).urls;
  expect(urls(10)).toHaveLength(2);
  expect(urls(10)[0]).toMatch(/\/full\/!360,360\/0\/default\.jpg$/);
  expect(urls(max_full_size + 1)).toHaveLength(1);
});

test('a video shows the image saved next to it, else one of its frames', () => {
  const source = manifest => cover_sources({ output: run(), path: 'a b/clip.mp4', kind: 'video' }, manifest, undefined, 360);
  expect(source(files(['a b/clip.mp4', 'a b/clip.jpg'])).urls).toHaveLength(2);
  expect(source(files(['a b/clip.mp4']))).toEqual({ urls: [], video: '/s/out/1/a%20b/clip.mp4' });
});
