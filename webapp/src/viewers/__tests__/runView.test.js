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
    const views = with_run_files([], manifest(['a/x.png', 'b/y.jpg', 'c/z.tif', 'd/w.exr', 'e/v.webp', 'f/u.html']), from_code);
    expect(views).toHaveLength(MAX_FILE_VIEWS);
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

describe('with_run_files: images, with visualizations added from the View options', () => {
  it('keeps showing the files the added ones don\'t show', () => {
    const added = [{ name: 'Cat', path: 'results/cat.png', added: true }];
    const views = with_run_files(added, { 'results/cat.png': {}, 'results/dog.png': {} }, { data: { sdk: {} } });
    expect(views).toEqual([{ name: 'Dog', path: 'results/dog.png', automatic: true }, ...added]);
  });
});
