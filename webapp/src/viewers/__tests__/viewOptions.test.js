/**
 * Which visualization a file is of, for the Output files.
 * Run with: cd webapp && npm test -- viewOptions
 */
import { has_viewer_options, is_readable, view_of_file, view_options_of } from '../viewOptions';

describe('view_of_file', () => {
  const views = [
    { name: 'All frames', path: ':frame/curves.json', type: 'pointcloud/txt', display: 'viewer' },
    { name: 'Curves', path: ':frame/curves.json', type: 'plotly/json' },
    { name: 'Last', path: '9/curves.json', type: 'text/plain' },
    { name: 'Hidden', path: 'debug.json', default_hidden: true },
    { name: 'No path', type: 'image/png' },
    { name: 'Not a pattern', path: ':a(' },
  ];
  it('is the first whose path matches the file, hidden or not', () => {
    expect(view_of_file(views, '9/curves.json').name).toBe('Curves');
    expect(view_of_file(views, 'debug.json').name).toBe('Hidden');
  });
  it('is none for the other files, or without visualizations', () => {
    expect(view_of_file(views, 'curves.json')).toBeUndefined();
    expect(view_of_file(undefined, 'curves.json')).toBeUndefined();
  });
});

it('tells the visualizations that change how a file opens', () => {
  expect(has_viewer_options({ name: 'Output', path: 'out.png', default_hidden: true })).toBe(false);
  expect(has_viewer_options({ name: 'Curves', path: 'curves.json', type: 'plotly/json' })).toBe(true);
});

it("gives viewers `key` as `row_key`: React keeps `key`", () => {
  expect(view_options_of({ path: 'peaks.csv', key: 'peak' })).toEqual({ path: 'peaks.csv', row_key: 'peak' });
});

it('knows files people can read', () => {
  expect(['curves.json', 'report.HTML', 'peaks.csv'].every(is_readable)).toBe(true);
  expect(['out.png', 'scan.nii.gz', 'video.mp4'].some(is_readable)).toBe(false);
});
