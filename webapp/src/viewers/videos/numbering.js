// The numbers of a video's frames, as the project counts them: a clip cut from a recording starts at the recording's frame
// 1200, or keeps every 2nd frame. The viewer, the browser and the server count a file's frames from 0 (their `index`):
// only what people read and type is a number. Without anything said, both are the same.
//   first_frame: the number of the file's first frame. frame_step: how much the number goes up at each frame
// Each is a number, or numbers by file, for runs with several videos: { front.mp4: 1200, rear.mp4: 1350 }
// Docs: /docs/viewers#frame-numbers

export const FROM_ZERO = Object.freeze({ first: 0, step: 1 });

const number_of = value => {
  // metadata often comes from spreadsheets, as text
  const number = typeof value === 'string' && value.trim() !== '' ? Number(value) : value;
  return typeof number === 'number' && Number.isFinite(number) ? number : undefined;
};
// for this file: by its path in the run's folder, else by its name
const for_file = (value, path) => {
  if (value === null || typeof value !== 'object') return number_of(value);
  const name = path.split('/').pop();
  return number_of(Object.hasOwn(value, path) ? value[path] : Object.hasOwn(value, name) ? value[name] : undefined);
};

// sources: objects that may have first_frame and frame_step, the first that says one wins: the run's, then qaboard.yaml's
export const numberingOf = (path, sources) => {
  const find = (key, is_valid = () => true) => sources.map(source => for_file(source?.[key], path)).find(value => value !== undefined && is_valid(value));
  const first = find('first_frame') ?? 0;
  const step = find('frame_step', value => value > 0) ?? 1;
  return first === 0 && step === 1 ? FROM_ZERO : { first, step };
};

export const isFromZero = ({ first, step }) => first === 0 && step === 1;

// without the noise of floating point numbers, e.g. with a step of 0.1
export const frameNumber = (index, { first, step }) => Number((first + index * step).toFixed(6));

// The file's frame that shows a number: with a step, the last one before it. Out of the file: negative, or too large
export const frameIndex = (number, { first, step }) => Math.floor((number - first) / step + 1e-6);

export const frameRange = (count, numbering) => `${frameNumber(0, numbering)}–${frameNumber(count - 1, numbering)}`;
