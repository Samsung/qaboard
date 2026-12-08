import { distinct_texts, hover_lines } from '../labels';
import { category_labels, distinct_label, distinct_labels } from '../report';

describe('distinct_texts', () => {
  it('leaves short values alone', () => {
    expect(distinct_texts(['fast', 'slow'])).toEqual(['fast', 'slow']);
    expect(distinct_texts(['a'.repeat(24), 'b'])).toEqual(['a'.repeat(24), 'b']);
    expect(distinct_texts([])).toEqual([]);
  });

  it('keeps the words that tell command lines apart, with their flag', () => {
    const cmd = crop => `--input /data/scenes/street.png --crop ${crop} --pipeline full --denoise nlm --sharpen unsharp`;
    expect(distinct_texts([cmd('0,0,640,480'), cmd('640,0,640,480')])).toEqual(['…--crop 0,0,640,480 …', '…--crop 640,0,640,480 …']);
  });

  it('keeps the part of paths that differs, between their separators', () => {
    const scene = k => `/mnt/datasets/isp/captures/2026-11/indoor/scene_000${k}/raw_frame.dng`;
    expect(distinct_texts([scene(1), scene(2), scene(3)])).toEqual(['…/scene_0001/…', '…/scene_0002/…', '…/scene_0003/…']);
    expect(distinct_texts(['/mnt/datasets/camera/img_0001.png', '/mnt/datasets/camera/img_0002.png'])).toEqual(['…/img_0001.png', '…/img_0002.png']);
    expect(distinct_texts(['C:\\data\\captures\\night\\a.raw', 'C:\\data\\captures\\night\\b.raw'])).toEqual(['…\\a.raw', '…\\b.raw']);
  });

  it('keeps the key of a JSON value that differs', () => {
    const preset = luma => `{"profile": "night", "nr": {"luma": ${luma}, "chroma": 0.6}, "lut": "v3"}`;
    expect(distinct_texts([preset(0.2), preset(0.3)])).toEqual(['…{"luma": 0.2, …', '…{"luma": 0.3, …']);
    // without spaces: around where they differ, from the key
    const compact = lr => `{"model":"resnet50","lr":${lr},"augment":true,"x":1}`;
    expect(distinct_texts([compact(0.01), compact(0.02)])).toEqual(['…"lr":0.01,"augment":tr…', '…"lr":0.02,"augment":tr…']);
  });

  it('cuts what remains, at most `max` characters, telling values apart', () => {
    const [only] = distinct_texts(['x'.repeat(100)], 20);
    expect(only).toHaveLength(20);
    const long = ['gaussian_blur_with_edge_preservation', 'median', 'bilateral'];
    expect(distinct_texts(long)).toEqual(['gaussian_bl…preservation', 'median', 'bilateral']);
    const weights = ['models/v1/weights_aaaaaaaaaaaaaaaaaaaaaa.pt', 'models/v1/weights_aaaaaaaaaaaaaaaaaaaaab.pt'];
    const labels = distinct_texts(weights);
    expect(new Set(labels).size).toBe(2);
    labels.forEach(label => expect(label.length).toBeLessThanOrEqual(24));
    // a value that's the start of another
    expect(new Set(distinct_texts(['a/b/', `a/b/${'c'.repeat(30)}`])).size).toBe(2);
  });
});

describe('hover_lines', () => {
  it('puts long values on lines, cut after separators', () => {
    expect(hover_lines('fast')).toBe('fast');
    expect(hover_lines('/mnt/calibration/camera-A/2026-11/luts/night/lut_v2/table.cube')).toBe('/mnt/calibration/camera-A/2026-11/luts/<br>night/lut_v2/table.cube');
    expect(hover_lines('x'.repeat(50), 20)).toBe(`${'x'.repeat(20)}<br>${'x'.repeat(20)}<br>${'x'.repeat(10)}`);
  });
});

describe('the labels of a parameter', () => {
  const paths = ['/mnt/datasets/isp/captures/night/scene_0001/raw.dng', '/mnt/datasets/isp/captures/night/scene_0002/raw.dng'];
  const parameter = { name: 'input', type: 'categorical', values: paths, choices: paths };

  it('are the same in the tables, the plots and the parallel coordinates', () => {
    expect(distinct_labels(parameter)).toEqual(new Map([[paths[0], '…/scene_0001/…'], [paths[1], '…/scene_0002/…']]));
    expect(distinct_label(paths[1], parameter)).toBe('…/scene_0002/…');
    expect(category_labels(parameter)).toEqual({ [paths[0]]: '…/scene_0001/…', [paths[1]]: '…/scene_0002/…' });
    // By parameters' choices have the default too: it doesn't change the labels
    expect(distinct_label(paths[0], { ...parameter, choices: [undefined, ...paths] })).toBe('…/scene_0001/…');
  });

  it('name values that aren\'t strings as JSON, like the parallel coordinates', () => {
    const rois = [{ x: 0, y: 0, w: 1920, h: 1080, label: 'full frame' }, { x: 960, y: 0, w: 1920, h: 1080, label: 'full frame' }];
    const labels = category_labels({ name: 'roi', type: 'categorical', choices: rois });
    expect(Object.keys(labels)).toEqual(rois.map(r => JSON.stringify(r)));
  });

  it('are left to the plot when short, or not categories', () => {
    expect(category_labels({ name: 'mode', type: 'categorical', choices: ['fast', 'slow'] })).toBeUndefined();
    expect(category_labels({ name: 'gain', type: 'real', values: [1, 2] })).toBeUndefined();
    expect(distinct_label(3, { name: 'gain', type: 'integer', values: [1, 3] })).toBe('3');
  });
});
