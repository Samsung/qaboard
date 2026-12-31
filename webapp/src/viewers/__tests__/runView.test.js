import { describe, it, expect } from 'vitest';

import { MAX_FILE_VIEWS, has_run_view, is_visualization_shown, run_shown, run_view, with_run_files } from '../runView';
import { presetRegions } from '../images/regionProviders';
import { config_tokens, configurationSummary } from '../../configurations/tokens';


const visualizations = [{ name: 'Output' }, { name: 'Histogram', default_hidden: true }, { name: 'Debug', default_hidden: true }];

describe('run_view', () => {
  it("merges the input's metadata, then the configurations in order: the last wins, regions add up", () => {
    const output = {
      test_input_metadata: { roi: [{ x: 0, y: 0, w: 1, h: 1, label: 'input' }], view: { show: ['Output'], images: { mode: 'wipe', analysis: 'stats' } } },
      configurations: [
        'base',
        { view: { show: ['Histogram'], images: { analysis: 'profiles', roi: [{ x: 1, y: 1, w: 1, h: 1, label: 'batch' }] } } },
        { roi: [{ x: 2, y: 2, w: 1, h: 1, label: 'legacy' }] },
      ],
    };
    const view = run_view(output);
    expect(view.show).toEqual(['Histogram']);
    expect(view.images).toMatchObject({ mode: 'wipe', analysis: 'profiles' });
    expect(view.images.roi.map(r => r.label)).toEqual(['input', 'batch', 'legacy']);
    expect(presetRegions(output).map(r => r.label)).toEqual(['input', 'batch', 'legacy']);
    expect(has_run_view(output)).toBe(true);
  });

  it('keeps what the images are compared with and how their difference shows, the last one whole', () => {
    const output = {
      test_input_metadata: { view: { images: { compare: 'gt/{name}', diff: { method: 'absolute', gain: 8 } } } },
      configurations: [{ view: { images: { target: 'input', diff: { method: 'deltaE', max: 3 } } } }],
    };
    expect(run_view(output).images).toMatchObject({ compare: 'gt/{name}', target: 'input', diff: { method: 'deltaE', max: 3 } });
    expect(run_view(output).images.diff).not.toHaveProperty('gain');
    expect(has_run_view({ configurations: [{ view: { images: { target: 'input' } } }] })).toBe(true);
  });

  it('takes last what run() found out, like where a clip starts', () => {
    const configurations = [{ view: { videos: { first_frame: 100, frame_step: 2 } } }];
    expect(run_view({ configurations, data: { params: { view: { videos: { first_frame: 1200 } } } } }).videos).toEqual({ first_frame: 1200, frame_step: 2 });
    // all the parameters returned, the configuration's view with them
    const view = { images: { roi: [{ x: 0, y: 0, w: 1, h: 1 }] } };
    expect(run_view({ configurations: [{ view }], data: { params: { view, gain: 2 } } }).images.roi).toHaveLength(1);
    expect(run_view({ data: { params: { view: 'left' } } })).toEqual({ images: { roi: [] } });
  });

  it("the numbers of the videos' frames aren't a view people can turn off", () => {
    expect(has_run_view({ configurations: [{ view: { videos: { first_frame: 1200, frame_step: 2 } } }] })).toBe(false);
    expect(has_run_view({ configurations: [{ view: { videos: { first_frame: 1200, mode: 'wipe' } } }] })).toBe(true);
  });

  it('is empty for runs that ask nothing, and regions alone are not a view', () => {
    expect(run_view({ configurations: ['base'] })).toEqual({ images: { roi: [] } });
    expect(run_view(undefined).images.roi).toEqual([]);
    expect(has_run_view({ configurations: [{ roi: [{ x: 0, y: 0, w: 1, h: 1 }] }] })).toBe(false);
  });

  it("leaves a project's own `view` parameter alone", () => {
    const output = { configurations: [{ view: 'left' }], extra_parameters: {} };
    expect(has_run_view(output)).toBe(false);
    expect(configurationSummary(output)).toBe('view: "left"');
    expect(config_tokens(output.configurations).map(t => t.key)).toEqual(['view']);
    // the hint is not a setting
    const hinted = { configurations: ['base', { view: { show: ['Histogram'] }, gain: 2 }], extra_parameters: {} };
    expect(configurationSummary(hinted)).toBe('base · gain: 2');
    expect(config_tokens(hinted.configurations).map(t => t.key ?? t.text)).toEqual(['base', 'gain']);
  });
});

describe('which visualizations a run shows', () => {
  const run = { configurations: [{ view: { show: ['Histogram', 'Not in qaboard.yaml'] } }] };
  const shown = (output, controls) => visualizations
    .filter(view => is_visualization_shown(view, controls, run_shown(output, visualizations)))
    .map(view => view.name);
  // like controls_defaults: the project's defaults are in controls.show
  const defaults = { show: { Histogram: false, Debug: false } };

  it("shows what the run asks for, instead of the project's defaults", () => {
    expect(shown({ configurations: [] }, defaults)).toEqual(['Output']);
    expect(shown(run, defaults)).toEqual(['Histogram']);
  });

  it('lets what users chose win, for all runs', () => {
    expect(shown(run, { show: { ...defaults.show, Debug: true } })).toEqual(['Histogram', 'Debug']);
    expect(shown(run, { show: { ...defaults.show, Output: false, Histogram: true } })).toEqual(['Histogram']);
    expect(shown(run, { ...defaults, run_views: false })).toEqual(['Output']);
  });

  it("ignores a run that names no visualization of the project", () => {
    expect(shown({ configurations: [{ view: { show: ['Typo'] } }] }, defaults)).toEqual(['Output']);
  });
});

describe('with_run_files: logged media', () => {
  const from_code = { data: { sdk: { script: 'train.py' } } };

  it('shows the logged media of runs started from code', () => {
    expect(with_run_files([], { 'media.jsonl': {}, 'series.json': {} }, from_code)).toEqual([
      { name: 'Logged series', path: 'series.json', type: 'series', automatic: true },
      { name: 'Logged media', path: 'media.jsonl', type: 'media', automatic: true },
    ]);
    const views = [{ name: 'Output', path: 'out.png' }];
    expect(with_run_files(views, { 'media.jsonl': {} }, { data: {} })).toBe(views);
    // projects that show it themselves choose where
    const listed = [{ name: 'Samples', type: 'media' }];
    expect(with_run_files(listed, { 'media.jsonl': {} }, from_code)).toBe(listed);
  });
});

describe('with_run_files: images and other files', () => {
  const from_code = { data: { sdk: { script: 'qa' } } };
  const manifest = paths => Object.fromEntries(paths.map(path => [path, {}]));
  const uploaded = [
    'run.json', 'metrics.json', 'system.series.json',
    'results/cat.png', 'results/dog.png', 'results/tree.png',
    ...[0, 1, 2, 3, 4, 5].map(i => `results/frames/frame_00${i}.png`),
  ];

  it("shows a folder's images, frames with a slider, next to the system metrics", () => {
    const views = with_run_files([], manifest(uploaded), from_code);
    expect(views.map(view => view.name)).toEqual(['System metrics', 'Frame', 'Cat', 'Dog', 'Tree']);
    expect(views.find(view => view.name === 'Frame')).toEqual({ name: 'Frame', path: 'results/frames/frame_:frame.png', automatic: true });
    expect(views.find(view => view.name === 'Cat')).toEqual({ name: 'Cat', path: 'results/cat.png', automatic: true });
  });

  it('shows many files of a folder as one visualization with a menu', () => {
    const names = ['cat', 'dog', 'tree', 'house', 'car', 'boat'];
    const views = with_run_files([], manifest([...names.map(name => `out/${name}.png`), 'out/clip.mp4', 'out/frames/f_1.jpg', 'out/frames/f_2.jpg']), from_code);
    expect(views).toEqual([
      { name: 'Out', path: 'out/:image.png', automatic: true },
      { name: 'F', path: 'out/frames/f_:f.jpg', automatic: true },
      { name: 'Clip', path: 'out/clip.mp4', automatic: true },
    ]);
  });

  it('shows at most a few', () => {
    const views = with_run_files([], manifest(['a/x.png', 'b/y.jpg', 'c/z.tif', 'd/w.bmp', 'e/v.webp', 'f/u.html']), from_code);
    expect(views).toHaveLength(MAX_FILE_VIEWS);
  });

  it('shows arrays after the rest: they can be anything', () => {
    const names = Array.from({ length: 6 }, (_, i) => `weights/layer_${'abcdef'[i]}.npy`);
    const views = with_run_files([], manifest([...names, 'state.npz', 'a.png', 'b.mp4', 'c.plotly.json', 'd.html']), from_code);
    expect(views.map(view => view.path)).toEqual(expect.arrayContaining(['a.png', 'b.mp4', 'c.plotly.json', 'd.html']));
    expect(views).toHaveLength(MAX_FILE_VIEWS);
    expect(with_run_files([], manifest(['a.png', 'temperature.npy']), from_code).map(view => view.path)).toEqual(['a.png', 'temperature.npy']);
  });

  it("doesn't show images the image server can't read", () => {
    const views = with_run_files([], manifest(['render.exr', 'render.png']), from_code);
    expect(views.map(view => view.path)).toEqual(['render.png']);
  });

  it("doesn't show the files of reports, logged media and QA-Board's own twice", () => {
    const views = with_run_files([], manifest(['junit.xml', 'media.jsonl', 'media/sample/0.png', '.qaboard/x.png', 'plot.html']), from_code);
    expect(views.map(view => view.path)).toEqual(['media.jsonl', 'junit.xml', 'plot.html']);
  });

  it("changes nothing for projects with visualizations, or runs not created from code", () => {
    const configured = [{ name: 'Output', path: 'output.png' }];
    expect(with_run_files(configured, manifest(uploaded), from_code).map(view => view.name)).toEqual(['System metrics', 'Output']);
    const views = [];
    expect(with_run_files(views, manifest(uploaded), { data: {} })).toBe(views);
  });
});

describe('with_run_files: events', () => {
  const names = (views, files, output, not_events) => with_run_files(views, Object.fromEntries(files.map(path => [path, {}])), output, not_events).map(view => view.name ?? view.path);

  it('shows them first, for the runs of `qa run` too', () => {
    const views = [{ name: 'Map', path: 'map.png' }];
    expect(names(views, ['map.png', 'drive.events.jsonl'], { data: {} })).toEqual(['Events', 'Map']);
  });

  it('names each file when there are several, at most four', () => {
    const files = ['e', 'd', 'c', 'b', 'a'].map(name => `${name}.events.jsonl`);
    expect(names([], files, { data: {} })).toEqual(['a', 'b', 'c', 'd'].map(name => `Events: ${name}.events.jsonl`));
  });

  it("leaves them to projects that list them, and leaves out files that aren't events", () => {
    const views = [{ name: 'Faults', path: 'log/faults.jsonl', type: 'events' }];
    expect(names(views, ['drive.events.jsonl', 'log/faults.jsonl'], { data: {} })).toEqual(['Faults']);
    expect(names([], ['events.jsonl'], { data: {} }, ['events.jsonl'])).toEqual([]);
  });
});

describe("with_run_files: the plots of recordings' topics", () => {
  const shown = (files, output = { data: {} }, views = []) => with_run_files(views, Object.fromEntries(files.map(path => [path, {}])), output).map(view => view.name);

  it('shows those next to a recording, after it, for the runs of `qa run` too', () => {
    const files = ['drive.mcap', 'drive.series.json', 'drive.events.jsonl', 'eval.series.json', 'system.series.json'];
    expect(shown(files, { data: { sdk: {} } })).toEqual(['Events', 'System metrics', 'Recording', 'Topics']);
    expect(shown(files)).toEqual(['Events', 'Topics']);
    expect(shown(['a.mcap', 'log/b.rrd', 'a.series.json', 'log/b.series.json', 'b.series.json'])).toEqual(['Topics: a.series.json', 'Topics: log/b.series.json']);
  });

  it('leaves them to projects that list them', () => {
    expect(shown(['drive.mcap', 'drive.series.json'], { data: { sdk: {} } }, [{ name: 'Speed', path: 'drive.series.json' }])).toEqual(['Recording', 'Speed']);
    // other plots aren't these
    expect(shown(['drive.mcap', 'drive.series.json'], undefined, [{ name: 'Machine', path: 'system.series.json' }])).toEqual(['Topics', 'Machine']);
  });
});

describe('with_run_files: trajectories', () => {
  const from_code = { data: { sdk: '1.0' } };
  const manifest = names => Object.fromEntries(names.map(name => [name, {}]));
  const shown = (files, views = []) => with_run_files(views, manifest(files), from_code).map(view => view.path);
  it('are shown without configuration, without the ground truths drawn with them', () => {
    expect(with_run_files([], manifest(['ate.json', 'estimate.tum', 'truth.tum']), from_code)).toEqual([{ name: 'Trajectory', path: 'estimate.tum', automatic: true }]);
    expect(shown(['a/estimate.tum', 'a/gt.tum', 'b/truth.tum'])).toEqual(['a/estimate.tum', 'b/truth.tum']);
  });
  it("not when the project says how to show them", () => {
    expect(shown(['estimate.tum'], [{ name: 'Poses', path: 'poses.tsv', type: '6dof/txt' }])).toEqual(['poses.tsv']);
  });
});

describe('with_run_files: 3D volumes', () => {
  const from_code = { data: { sdk: {} } };
  const shown = (paths, views = []) => with_run_files(views, Object.fromEntries(paths.map(path => [path, {}])), from_code)
    .filter(view => view.automatic);

  it('shows a volume, with the label map and the ground truth next to it over it', () => {
    expect(shown(['volume.nii.gz', 'labels.nii.gz', 'labels.truth.nii'])).toEqual([
      { name: 'Volume', path: 'volume.nii.gz', path_labels: 'labels.nii.gz', path_groundtruth: 'labels.truth.nii', automatic: true },
    ]);
    expect(shown(['ct.nii', 'Segmentation.nii', 'ground_truth.nii'])).toMatchObject([{ path: 'ct.nii', path_labels: 'Segmentation.nii', path_groundtruth: 'ground_truth.nii' }]);
    expect(shown(['volume.nii'])).toEqual([{ name: 'Volume', path: 'volume.nii', automatic: true }]);
  });

  it('gives each volume the maps named after it, else those of its folder', () => {
    expect(shown(['case-1.nii', 'case-1.seg.nii', 'case-10.nii', 'case-10.seg.nii', 'case-2.nii', 'truth.nii'])).toEqual([
      { name: 'Volume: case-1.nii', path: 'case-1.nii', path_labels: 'case-1.seg.nii', path_groundtruth: 'truth.nii', automatic: true },
      { name: 'Volume: case-10.nii', path: 'case-10.nii', path_labels: 'case-10.seg.nii', path_groundtruth: 'truth.nii', automatic: true },
      { name: 'Volume: case-2.nii', path: 'case-2.nii', path_groundtruth: 'truth.nii', automatic: true },
    ]);
    expect(shown(['a/ct.nii', 'b/ct.nii', 'b/ct_label.nii'])).toMatchObject([{ path: 'a/ct.nii' }, { path: 'b/ct.nii', path_labels: 'b/ct_label.nii' }]);
    expect(shown(['a/ct.nii', 'b/ct.nii', 'b/ct_label.nii'])[0]).not.toHaveProperty('path_labels');
  });

  it('shows a label map without its volume, and leaves volumes to projects that list one', () => {
    expect(shown(['labels.nii'])).toEqual([{ name: 'Volume', path: 'labels.nii', automatic: true }]);
    expect(shown(['volume.nii', 'labels.nii'], [{ name: 'Scan', path: 'volume.nii' }])).toEqual([]);
    expect(shown(['volume.nii', 'labels.nii'], [{ name: 'Scan', path: 'scan.bin', type: 'volume/nifti' }])).toEqual([]);
  });
});

describe('with_run_files: images, with visualizations added from the View options', () => {
  it('keeps showing the files the added ones don\'t show', () => {
    const added = [{ name: 'Cat', path: 'results/cat.png', added: true }];
    const views = with_run_files(added, { 'results/cat.png': {}, 'results/dog.png': {} }, { data: { sdk: {} } });
    expect(views).toEqual([{ name: 'Dog', path: 'results/dog.png', automatic: true }, ...added]);
  });
});
