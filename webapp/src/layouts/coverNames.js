// What the names of a run's images say: which one is its result, and which of its frames stands for the others.
// Pure functions, for cover.js.

// From the image people look for to the one that says the least about the run. `unknown`: names say nothing, the
// project's order decides
export const roles = ['result', 'unknown', 'partial', 'given', 'aside'];
const words = {
  // made to understand the result
  aside: `debug dbg tmp temp intermediate histogram histograms hist legend colorbar palette plot plots curve curves graph graphs
    confusion matrix profile spectrum diff difference delta error errors residual residuals`,
  result: `output outputs out result results final render rendered restored denoised enhanced processed upscaled fused prediction
    predictions predicted pred preds overlay overlays annotated detection detections detected reconstruction reconstructed recon generated
    sample samples`,
  // the same whatever the code does
  given: `input inputs source src original originals orig gt truth groundtruth label labels target targets expected reference ref
    baseline golden`,
  // a part of the result, that says little alone
  partial: `mask masks alpha matte edge edges crop crops heatmap heatmaps attention depth flow normals`,
};
const role_of_word = new Map(Object.entries(words).flatMap(([role, text]) => text.split(/\s+/).map(word => [word, role])));

// "predictedMask_01" -> ["predicted", "mask"]
const words_of = name => String(name ?? '').replace(/([a-z])([A-Z])/g, '$1 $2').toLowerCase().split(/[^a-z]+/).filter(Boolean);

// null: the name doesn't say. A result or something given is what its first word says: "Prediction vs ground truth",
// "expected output"
export const role_of_name = name => {
  const all = words_of(name);
  // alone only: "raw", but "ISP stage (raw, demosaic...)"
  if (all.join() === 'raw') return 'given';
  const found = all.map(word => role_of_word.get(word)).filter(Boolean);
  if (found.includes('aside')) return 'aside';
  return found.find(role => role !== 'partial') ?? found[0] ?? null;
};

// The role of an image, from the names people gave it, the most precise first, then its file's and its folders'. All
// the outputs are in some folder called "output": folders only say what isn't a result
export const role_of = (names, path = '') => {
  const folders = path.split('/');
  const stem = folders.pop().replace(/\.[^.]+$/, '');
  for (const name of [...names, stem]) {
    const role = role_of_name(name);
    if (role) return role;
  }
  return folders.map(role_of_name).findLast(role => role && role !== 'result') ?? 'unknown';
};

// Which value of a number in the files' names stands for the others. The last one of what makes progress, e.g. a
// training. The first one of what only numbers things, that runs don't all have as many of. Else, for the frames of a
// video, the middle: it starts and ends with black
const progress = new Set('step steps iter iters iteration iterations epoch epochs stage pass round checkpoint ckpt generation level'.split(' '));
const numbering = new Set('image images img imgs sample samples index idx id item camera cameras cam view crop roi tile channel layer'.split(' '));
const start_of = (name, length) => {
  const all = words_of(name);
  if (all.some(word => progress.has(word))) return length - 1;
  return all.some(word => numbering.has(word)) ? 0 : Math.floor((length - 1) / 2);
};

const middle_of = sorted => sorted[Math.floor(sorted.length / 2)];
// much smaller than the others once compressed: black, or nothing on it
const blank_ratio = 0.25;

// The frame to show, among files that differ by numbers: [{ path, numbers: { [name]: "012" }, size }]
export const pick_frame = files => {
  let left = files;
  const sizes = files.map(file => file.size).filter(Boolean).sort((a, b) => a - b);
  const blank_below = sizes.length > 2 ? middle_of(sizes) * blank_ratio : 0;
  for (const name of Object.keys(files[0]?.numbers ?? {})) {
    const values = [...new Set(left.map(file => file.numbers[name]))].sort((a, b) => a - b);
    const start = start_of(name, values.length);
    // the closest to where we'd start, that isn't blank
    const nearest = values.map((value, index) => [Math.abs(index - start), value]).sort((a, b) => a[0] - b[0]).map(([, value]) => value);
    const shows = value => left.some(file => file.numbers[name] === value && !(file.size < blank_below));
    const value = nearest.find(shows) ?? nearest[0];
    left = left.filter(file => file.numbers[name] === value);
  }
  return left[0]?.path ?? null;
};
