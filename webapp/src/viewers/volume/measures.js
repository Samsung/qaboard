// What the viewer measures for each label, from the volumes it has already loaded: the image's mean and standard
// deviation inside the label, and the label's Dice score against the ground truth.
// The maps can have 134 million voxels: the work is a generator that stops after each slice, so that the page stays
// responsive. In the worker, the voxels would have to be copied there: they stay on the page, to be drawn.

const same_grid = (a, b) => !!a && !!b && a.dims.every((n, i) => n === b.dims[i]);

// volume: the image; labels: a label map with its `labels` (label_stats); groundtruth: another, or undefined.
// -> { label: { mean, std, dice } }. mean and std (of all the voxels: the population's) are undefined for labels that
// aren't in the map, or where the image has no finite value. dice is 2 |A ∩ B| / (|A| + |B|), A the label in this map
// and B in the ground truth: 0 when only one of them has it. Maps on other grids aren't measured.
export function* measure_steps(volume, labels, groundtruth) {
  const { data, slope = 1, inter = 0 } = volume;
  const with_values = same_grid(volume, labels);
  const with_truth = same_grid(groundtruth, labels);
  const found = new Map();
  const entry = label => {
    if (!found.has(label)) found.set(label, { count: 0, mean: 0, squares: 0, both: 0 });
    return found.get(label);
  };
  labels.labels.forEach(({ label }) => entry(label));
  if (with_truth) groundtruth.labels.forEach(({ label }) => entry(label));

  const [nx, ny, nz] = labels.dims;
  const slice = nx * ny;
  let last, current; // neighbors have the same label, most of the time
  for (let z = 0; z < nz && (with_values || with_truth); z++) {
    for (let i = z * slice; i < (z + 1) * slice; i++) {
      const label = labels.data[i];
      if (!label) continue;
      if (label !== last) {
        last = label;
        // maps with too many labels: those we don't list
        current = found.get(label);
      }
      if (!current) continue;
      if (with_truth && groundtruth.data[i] === label) current.both++;
      if (!with_values) continue;
      const value = data[i] * slope + inter;
      if (!Number.isFinite(value)) continue;
      // Welford's algorithm: exact when the values are far from 0
      const delta = value - current.mean;
      current.count++;
      current.mean += delta / current.count;
      current.squares += delta * (value - current.mean);
    }
    yield;
  }

  const size = map => new Map(map.labels.map(({ label, count }) => [label, count]));
  const sizes = size(labels);
  const true_sizes = with_truth ? size(groundtruth) : undefined;
  return Object.fromEntries([...found].map(([label, { count, mean, squares, both }]) => [label, {
    mean: count ? mean : undefined,
    std: count ? Math.sqrt(squares / count) : undefined,
    dice: with_truth ? 2 * both / ((sizes.get(label) ?? 0) + (true_sizes.get(label) ?? 0)) : undefined,
  }]));
}

const FRAME = 12; // ms of work before the page can draw and answer
const pause = () => new Promise(resolve => { setTimeout(resolve, 0); });

export const measure_labels = async (volume, labels, groundtruth, { signal } = {}) => {
  const steps = measure_steps(volume, labels, groundtruth);
  let since = performance.now();
  for (;;) {
    const { done, value } = steps.next();
    if (done) return value;
    if (performance.now() - since > FRAME) {
      await pause();
      signal?.throwIfAborted();
      since = performance.now();
    }
  }
};

// "35.1 ± 12.0": as many decimals as the deviation's two first digits need
export const format_mean = ({ mean, std } = {}) => {
  if (mean === undefined) return '';
  const largest = Math.max(Math.abs(mean), std);
  if (largest !== 0 && (largest < 1e-3 || largest >= 1e7)) return `${mean.toExponential(2)} ± ${std.toExponential(1)}`;
  const digits = std > 0 ? 1 - Math.floor(Math.log10(std)) : Number.isInteger(mean) ? 0 : 3;
  const decimals = Math.min(6, Math.max(0, digits));
  return `${mean.toFixed(decimals)} ± ${std.toFixed(decimals)}`;
};
