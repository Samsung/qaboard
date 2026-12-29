// The files of numbers that are open, and what the viewer asks about them. Runs in a Web Worker (worker.js) when there is
// one, so that fields of millions of values don't freeze the page; the numbers stay there: the page gets tiles of
// colors, statistics, and the values it writes. Else here (tests).
//
// A plane is named by `ref`: { file, variable, at } (the variable's index, the indices of its steps). Planes are read again
// from their file when they were dropped to make room.
import { colors_of } from './colors';
import { why_not_subtract } from './grid';
import { difference_levels, difference_stats, draw_tile, plane_levels, plane_stats, region_values } from './plane';
import { open_field } from './readers';

const BUDGET = 1.5 * 2 ** 30;
const files = new Map();
// key => { promise, bytes, file(s) }, the least recently used first
const kept = new Map();

const key_of = ({ file, variable, at }) => JSON.stringify([file, variable, at]);
const keep = (key, of, make) => {
  let entry = kept.get(key);
  if (entry) kept.delete(key);
  else {
    entry = { of, bytes: 0, promise: null };
    entry.promise = make().then(value => {
      entry.bytes = value.bytes;
      let total = 0;
      for (const { bytes } of kept.values()) total += bytes;
      for (const [other, { bytes }] of kept) {
        if (total <= BUDGET) break;
        if (other === key || !bytes) continue;
        kept.delete(other);
        total -= bytes;
      }
      return value;
    });
    entry.promise.catch(() => kept.delete(key));
  }
  kept.set(key, entry);
  return entry.promise;
};

const file_of = id => {
  const file = files.get(id);
  if (!file) throw new Error('This file was closed');
  return file;
};
const plane_of = ref => keep(key_of(ref), [ref.file], async () => {
  const { variables } = await file_of(ref.file);
  const variable = variables[ref.variable];
  const at = variable.steps.map(({ size }, i) => Math.min(size - 1, Math.max(0, ref.at?.[i] ?? 0)));
  const { data, grid = {} } = await variable.read(at);
  const plane = { width: variable.width, height: variable.height, data };
  return {
    ...plane,
    unit: variable.unit,
    grid,
    steps: variable.steps.map(({ name, unit, calendar, values }, i) => ({ name, unit, calendar, index: at[i], value: values?.[at[i]] })),
    stats: plane_stats(plane),
    levels: plane_levels(plane),
    // with its smaller versions
    bytes: data.byteLength * 4 / 3,
  };
});
const difference_of = (first, second) => keep(`${key_of(first)}-${key_of(second)}`, [first.file, second.file], async () => {
  const [a, b] = await Promise.all([plane_of(first), plane_of(second)]);
  return { stats: difference_stats(a, b), levels: difference_levels(a, b), bytes: a.width * a.height * 4 / 3 };
});

export const tasks = {
  open: async ({ file, buffer }) => {
    const opening = open_field(buffer);
    files.set(file, opening);
    opening.catch(() => files.delete(file));
    const { format, refused = [], variables } = await opening;
    return { format, refused, variables: variables.map(variable => ({ ...variable, read: undefined })) };
  },
  close: async ({ file }) => {
    const closing = files.get(file);
    files.delete(file);
    closing?.then(({ close }) => close?.(), () => {});
    for (const [key, { of }] of kept) if (of.includes(file)) kept.delete(key);
  },
  describe: async ref => {
    const { width, height, unit, stats, grid: { positions, ...grid }, steps } = await plane_of(ref);
    // a coordinate per value stays here, with the values
    return { width, height, unit, stats, steps, grid: { ...grid, curvilinear: !!positions } };
  },
  // first - second: its statistics, or why they can't be subtracted
  compare: async ({ first, second, labels }) => {
    const [a, b] = await Promise.all([plane_of(first), plane_of(second)]);
    const refused = why_not_subtract(a, b, labels);
    if (refused) return { refused };
    return { refused: null, stats: (await difference_of(first, second)).stats };
  },
  tile: async ({ first, second, scale, x, y, window, colormap }) => {
    const { levels } = second ? await difference_of(first, second) : await plane_of(first);
    return draw_tile(levels(scale), { x, y, window, lut: colors_of(colormap), is_difference: !!second });
  },
  values: async ({ ref, region }) => ({ width: region.w, height: region.h, data: region_values(await plane_of(ref), region) }),
};
// what a task's answer gives away: moved to the page, not copied
export const transferred = result => [result?.pixels?.buffer, result?.data?.buffer].filter(Boolean);
