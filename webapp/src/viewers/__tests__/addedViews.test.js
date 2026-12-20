/**
 * Visualizations added from the web app, and the ones suggested from the runs' files.
 * Run with: cd webapp && npm test -- addedViews
 */
import { added_view, matches, preview_path, suggest_views, with_added_views, yaml_snippet } from '../addedViews';
import { generateViewPaths, parseVisualizationOptions } from '../../utils/dynamicOptions';

const manifest = paths => Object.fromEntries(paths.map(path => [path, { st_size: 1 }]));
const frames = (n, file = 'output.jpg', prefix = '') => Array.from({ length: n }, (_, i) => `${prefix}${String(i).padStart(3, '0')}/${file}`);

describe('suggest_views', () => {
  test('files that differ by a number become a path with an option', () => {
    const [suggestion] = suggest_views([manifest(frames(3)), manifest(frames(5))]);
    expect(suggestion).toMatchObject({ path: ':frame/output.jpg', name: 'Output', kind: 'image', nb_runs: 2, nb_files: 5 });
    // the cards find the files, and its option
    expect(matches(suggestion.path, '004/output.jpg')).toBe(true);
    expect(Object.keys(parseVisualizationOptions([suggestion]).options)).toEqual(['frame']);
    expect(generateViewPaths(suggestion, { frame: ['002'] }, { new: manifest(frames(3)) })).toEqual(['002/output.jpg']);
  });

  test('numbers in the middle of a name say where they end', () => {
    const files = ['frame_1_debug.png', 'frame_2_debug.png'];
    const [suggestion] = suggest_views([manifest(files)]);
    expect(suggestion.path).toBe('frame_:frame(\\d+)_debug.png');
    expect(files.every(file => matches(suggestion.path, file))).toBe(true);
    expect(generateViewPaths(suggestion, { frame: ['2'] }, { new: manifest(files) })).toEqual(['frame_2_debug.png']);
  });

  test('numbers that never change stay as they are', () => {
    const [suggestion] = suggest_views([manifest(['model_v2/result.png']), manifest(['model_v2/result.png'])]);
    expect(suggestion.path).toBe('model_v2/result.png');
    expect(suggestion.nb_runs).toBe(2);
  });

  test('the same files in several folders: a folder option', () => {
    const files = ['cameras/left/depth.png', 'cameras/right/depth.png', 'cameras/top/depth.png'];
    const [suggestion] = suggest_views([manifest(files)]);
    expect(suggestion.path).toBe('cameras/:cameras/depth.png');
    expect(suggestion.name).toBe('Depth');
    expect(files.every(file => matches(suggestion.path, file))).toBe(true);
  });

  test('ranks by runs, then images first; skips logs, what QA-Board writes, and what views show', () => {
    const run = manifest(['log.txt', 'run.json', 'metrics.json', '.hidden.png', 'notes.txt', 'report.html', 'a.png', 'media/x/0.png', 'shown.png']);
    const suggestions = suggest_views([run, manifest(['report.html'])], [{ name: 'Shown', path: 'shown.png' }]);
    expect(suggestions.map(s => s.path)).toEqual(['report.html', 'a.png']);
  });

  test('names are unique, also with the views', () => {
    const suggestions = suggest_views([manifest(['a/output.png', 'b/output.jpg'])], [{ name: 'Output', path: 'other.png' }]);
    expect(suggestions.map(s => s.name).sort()).toEqual(['Output2', 'Output3']);
  });

  test("skips files whose names mean something in paths: cards can't show them", () => {
    expect(suggest_views([manifest(['plot (final).png', 'a:b.png'])])).toEqual([]);
  });
});

test('preview_path counts the files and runs a path shows', () => {
  const manifests = [manifest(frames(3)), manifest(['other.png']), undefined];
  expect(preview_path(':frame/output.jpg', manifests)).toEqual({ nb_runs: 1, nb_files: 3, examples: ['000/output.jpg', '001/output.jpg', '002/output.jpg'] });
  expect(preview_path('other.png', manifests)).toMatchObject({ nb_runs: 1, nb_files: 1 });
  expect(preview_path('', manifests)).toMatchObject({ nb_files: 0 });
});

test('with_added_views adds them to the configuration, the same object each time', () => {
  const config = { outputs: { visualizations: [{ name: 'A', path: 'a.png' }], detailed_views: [{ name: 'B', path: 'b.png' }] } };
  expect(with_added_views(config, undefined)).toBe(config);
  const added = [added_view(':frame/output.jpg', '', config.outputs.visualizations), { junk: 1 }];
  const result = with_added_views(config, added);
  expect(result.outputs.visualizations.map(v => v.name)).toEqual(['A', 'B', 'Output']);
  expect(result.outputs.visualizations[2].added).toBe(true);
  expect(with_added_views(config, [...added])).toBe(result);
});

test('yaml_snippet quotes paths', () => {
  expect(yaml_snippet([{ name: 'Output', path: ':frame(\\d+)/x.png' }])).toBe(
    'outputs:\n  visualizations:\n    - name: "Output"\n      path: ":frame(\\\\d+)/x.png"\n'
  );
});
