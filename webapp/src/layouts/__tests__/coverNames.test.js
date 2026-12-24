// What the names of images say: which one is the result, and which frame stands for the others
import { pick_frame, role_of, role_of_name } from '../coverNames';

test('names tell results from what is given, partial, or made to understand them', () => {
  const said = names => Object.fromEntries(names.map(name => [name, role_of_name(name)]));
  expect(said(['Output', 'predictedMask', 'Prediction vs ground truth', 'val/samples', 'input_denoised'])).toEqual({
    Output: 'result', predictedMask: 'result', 'Prediction vs ground truth': 'result', 'val/samples': 'result', input_denoised: 'given',
  });
  expect(said(['Input', 'gt', 'Expected output', 'GT overlay', 'raw'])).toEqual({ Input: 'given', gt: 'given', 'Expected output': 'given', 'GT overlay': 'given', raw: 'given' });
  expect(said(['Mask', 'attention_map'])).toEqual({ Mask: 'partial', attention_map: 'partial' });
  expect(said(['Edge strength (debug)', 'Output histogram', 'colorbar', 'error-map'])).toEqual({
    'Edge strength (debug)': 'aside', 'Output histogram': 'aside', colorbar: 'aside', 'error-map': 'aside',
  });
  expect(said(['Photo', 'ISP stage (1 raw, 2 demosaic)', 'Outdoor', 'Noise reduction'])).toEqual({ Photo: null, 'ISP stage (1 raw, 2 demosaic)': null, Outdoor: null, 'Noise reduction': null });
});

test('what people named decides before the file, and the file before its folders', () => {
  expect(role_of(['Result'], 'debug/last.png')).toBe('result');
  expect(role_of(['Photo'], 'debug/last.png')).toBe('aside');
  expect(role_of(['Photo'], 'debug/output.png')).toBe('result');
  // most outputs are in such a folder: it says nothing
  expect(role_of(['Photo'], 'output/photo.png')).toBe('unknown');
  expect(role_of([], 'output/masks/001.png')).toBe('partial');
});

const frames = (name, sizes) => sizes.map((size, i) => ({ path: `${name}_${i}.png`, numbers: { [name]: String(i) }, size }));

test('a frame from the middle stands for a video, the last step for a training, the first one for what is only numbered', () => {
  const sizes = [90, 100, 110, 100, 95];
  expect(pick_frame(frames('frame', sizes))).toBe('frame_2.png');
  expect(pick_frame(frames('epoch', sizes))).toBe('epoch_4.png');
  expect(pick_frame(frames('camera', sizes))).toBe('camera_0.png');
  expect(pick_frame([])).toBeNull();
});

test('not a blank frame: black compresses to nothing', () => {
  expect(pick_frame(frames('image', [2, 2, 100, 110, 90]))).toBe('image_2.png');
  expect(pick_frame(frames('step', [100, 110, 90, 1]))).toBe('step_2.png');
  // without sizes, or when they're all alike, nothing is blank
  expect(pick_frame(frames('image', [undefined, undefined, undefined]))).toBe('image_0.png');
});

test('files with several numbers', () => {
  const files = ['0', '1'].flatMap(camera => ['08', '09', '10'].map(frame => ({ path: `${camera}/${frame}.png`, numbers: { camera, frame }, size: 50 })));
  expect(pick_frame(files)).toBe('0/09.png');
});
