/**
 * Where the input's regions are on the images of a run about a region of it (regionPlacement.js), once the viewer scaled them.
 * Run with: cd webapp && npm test -- regionPlacement
 */
import { clipRegion } from '../../../image-viewer/regions';
import { annotationProvider, annotationsToRegions, qaboardAnnotationsToRegions, regionProviders, regions_on_image } from '../regionProviders';

// a 1000x500 input, and a run about its 200x100 region at (100, 50)
const region = { type: 'bbox', x: 100, y: 50, w: 200, h: 100 };
const on_crop = { configurations: [], test_input_metadata: {}, extra_parameters: { input_region: region }, data: { annotations: [{ id: 'a', region: { ...region, image_width: 1000, image_height: 500 } }] } };
const provider = id => regionProviders().find(p => p.id === id);
const found = { sets: [{ id: 1, name: 's' }], annotations: [[120, 60, 40, 20], [280, 100, 100, 100], [600, 300, 10, 10]].map(([x, y, w, h], id) => ({ id, set_id: 1, labels: [`box${id}`], region: { type: 'bbox', x, y, w, h } })), image_width: 1000, image_height: 500 };
// where the viewer draws them on an image of this size
const drawn = (provider_, regions, output, size, known = size) => regions_on_image(provider_, regions, output, known).map(r => clipRegion(r, size));

test("QA-Board's annotations: moved by the crop's corner, cut at its edges, those outside left out", () => {
  const { regions } = qaboardAnnotationsToRegions(found);
  const qaboard = provider('annotations-qaboard');
  const expected = [{ x: 20, y: 10, w: 40, h: 20 }, { x: 180, y: 50, w: 20, h: 50 }];
  expect(drawn(qaboard, regions, on_crop, { width: 200, height: 100 })).toEqual(expected);
  // the crop at another scale
  expect(drawn(qaboard, regions, on_crop, { width: 400, height: 200 })[0]).toEqual({ x: 40, y: 20, w: 80, h: 40 });
  // before the image's size is known: the crop
  expect(drawn(qaboard, regions, on_crop, { width: 200, height: 100 }, null)).toEqual(expected);
  // drawn on the input at half its size
  const half = qaboardAnnotationsToRegions({ ...found, annotations: [{ ...found.annotations[0], region: { x: 60, y: 30, w: 20, h: 10, image_width: 500, image_height: 250 } }] }).regions;
  expect(drawn(qaboard, half, on_crop, { width: 200, height: 100 })).toEqual([expected[0]]);
});

test('code that writes the whole image: the regions stay where they are', () => {
  // not shaped like the input: a square region
  const square = { type: 'bbox', x: 100, y: 50, w: 80, h: 80 };
  const run = with_size => ({ ...on_crop, extra_parameters: { input_region: square }, data: with_size ? { annotations: [{ id: 'a', region: { ...square, image_width: 1000, image_height: 500 } }] } : {} });
  const { regions } = qaboardAnnotationsToRegions(found);
  const place = (output, size) => drawn(provider('annotations-qaboard'), regions, output, size)[0];
  expect(place(run(true), { width: 1000, height: 500 })).toEqual({ x: 120, y: 60, w: 40, h: 20 });
  expect(place(run(true), { width: 500, height: 250 })).toEqual({ x: 60, y: 30, w: 20, h: 10 });
  expect(place(run(true), { width: 80, height: 80 })).toEqual({ x: 20, y: 10, w: 40, h: 20 });
  // nobody says the input's size
  expect(place(run(false), { width: 1000, height: 500 })).toEqual({ x: 120, y: 60, w: 40, h: 20 });
  expect(place(run(false), { width: 160, height: 160 })).toEqual({ x: 40, y: 20, w: 80, h: 40 });
  // a region shaped like the input: the whole image has its size
  expect(place(on_crop, { width: 1000, height: 500 })).toEqual({ x: 120, y: 60, w: 40, h: 20 });
});

test('a run about some time of a video: its frames are whole, but with a box', () => {
  const { regions } = qaboardAnnotationsToRegions({ ...found, annotations: [...found.annotations, { id: 9, set_id: 1, labels: ['horn'], region: { type: 'interval', start: 1, end: 2, x: 120, y: 60, w: 40, h: 20 } }] });
  // an image has no time: only the boxes
  expect(regions).toHaveLength(3);
  const time = { type: 'interval', start: 1.5, end: 4 }, qaboard = provider('annotations-qaboard');
  const about = input_region => ({ ...on_crop, extra_parameters: { input_region }, data: { annotations: [{ id: 'a', region: { ...input_region, ...('x' in input_region ? { image_width: 1000, image_height: 500 } : {}) } }] } });
  expect(regions_on_image(qaboard, regions, about(time), { width: 200, height: 100 })).toBe(regions);
  expect(drawn(qaboard, regions, about({ ...region, ...time }), { width: 200, height: 100 })[0]).toEqual({ x: 20, y: 10, w: 40, h: 20 });
});

test("the presets, and the site's annotations, are in the input's pixels too", () => {
  const presets = provider('presets'), run = { ...on_crop, test_input_metadata: { width: 1000, height: 500, roi: [{ x: 120, y: 60, w: 40, h: 20, label: 'face' }] } };
  const size = { width: 200, height: 100 };
  expect(drawn(presets, presets.regions({ output_new: run }), run, size)).toEqual([{ x: 20, y: 10, w: 40, h: 20 }]);
  const site = annotationProvider({ id: 'defects', label: 'Defects' });
  const { regions } = annotationsToRegions({ groups: [{ id: 1, label: 'g' }], annotations: [{ id: 1, group: 1, x: 120, y: 60, w: 40, h: 20 }] }, 'Defects', { imageWidth: 1000, imageHeight: 500 });
  expect(drawn(site, regions, on_crop, size)).toEqual([{ x: 20, y: 10, w: 40, h: 20 }]);
});

test("runs on the whole input, and regions found on the images themselves, don't move", () => {
  const { regions } = qaboardAnnotationsToRegions(found);
  expect(regions_on_image(provider('annotations-qaboard'), regions, { ...on_crop, extra_parameters: {} }, null)).toBe(regions);
  expect(regions_on_image(provider('auto-yiq'), regions, on_crop, null)).toBe(regions);
});
