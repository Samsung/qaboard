// The distance from each point of a cloud to the nearest point of another, e.g. of a map to its ground truth
// (CloudCompare's "cloud to cloud distance"), with a k-d tree: exact, in O(n log n).

const LEAF = 8;

const swap = (index, i, j) => {
  const t = index[i];
  index[i] = index[j];
  index[j] = t;
};

// Puts the kth smallest value on `axis` at k, smaller before, larger after (Hoare's selection, as in kdbush)
const select = (index, positions, axis, left, right, k) => {
  const value = i => positions[3 * index[i] + axis];
  while (right > left) {
    const pivot = value(k);
    swap(index, left, k);
    if (value(right) > pivot) swap(index, left, right);
    let i = left;
    let j = right;
    while (i < j) {
      swap(index, i, j);
      i++;
      j--;
      while (value(i) < pivot) i++;
      while (value(j) > pivot) j--;
    }
    if (value(left) === pivot) swap(index, left, j);
    else {
      j++;
      swap(index, j, right);
    }
    if (j <= k) left = j + 1;
    if (k <= j) right = j - 1;
  }
};

// positions: Float32Array of x y z. The tree is implicit: the range [lo, hi) is split at its middle, on axes[middle].
export const build_tree = positions => {
  const n = Math.floor(positions.length / 3);
  const index = new Uint32Array(n);
  for (let i = 0; i < n; i++) index[i] = i;
  const axes = new Uint8Array(n);
  const stack = [0, n];
  while (stack.length) {
    const hi = stack.pop();
    const lo = stack.pop();
    if (hi - lo <= LEAF) continue;
    // split along the axis where the points spread the most: from a sample of them
    const min = [Infinity, Infinity, Infinity];
    const max = [-Infinity, -Infinity, -Infinity];
    const every = Math.max(1, Math.floor((hi - lo) / 128));
    for (let k = lo; k < hi; k += every) {
      const p = 3 * index[k];
      for (let a = 0; a < 3; a++) {
        const v = positions[p + a];
        if (v < min[a]) min[a] = v;
        if (v > max[a]) max[a] = v;
      }
    }
    const spread = [0, 1, 2].map(a => max[a] - min[a]);
    const axis = spread[0] >= spread[1] && spread[0] >= spread[2] ? 0 : spread[1] >= spread[2] ? 1 : 2;
    const middle = (lo + hi) >>> 1;
    select(index, positions, axis, lo, hi - 1, middle);
    axes[middle] = axis;
    stack.push(lo, middle, middle + 1, hi);
  }
  // the points in the tree's order, next to each other
  const points = new Float32Array(3 * n);
  for (let k = 0; k < n; k++) {
    const p = 3 * index[k];
    points[3 * k] = positions[p];
    points[3 * k + 1] = positions[p + 1];
    points[3 * k + 2] = positions[p + 2];
  }
  return { points, axes, n };
};

// the query, and the best distance so far (squared): module state, for speed
let qx = 0, qy = 0, qz = 0, best = Infinity, best_k = -1;
let tree_points = null, tree_axes = null;

const visit = k => {
  const dx = tree_points[3 * k] - qx;
  const dy = tree_points[3 * k + 1] - qy;
  const dz = tree_points[3 * k + 2] - qz;
  const d = dx * dx + dy * dy + dz * dz;
  if (d < best) { best = d; best_k = k; }
};

const search = (lo, hi) => {
  const points = tree_points;
  if (hi - lo <= LEAF) {
    for (let k = lo; k < hi; k++) {
      const dx = points[3 * k] - qx;
      const dy = points[3 * k + 1] - qy;
      const dz = points[3 * k + 2] - qz;
      const d = dx * dx + dy * dy + dz * dz;
      if (d < best) { best = d; best_k = k; }
    }
    return;
  }
  const middle = (lo + hi) >>> 1;
  const axis = tree_axes[middle];
  const dx = points[3 * middle] - qx;
  const dy = points[3 * middle + 1] - qy;
  const dz = points[3 * middle + 2] - qz;
  const d = dx * dx + dy * dy + dz * dz;
  if (d < best) { best = d; best_k = middle; }
  const diff = axis === 0 ? -dx : axis === 1 ? -dy : -dz;
  if (diff < 0) {
    search(lo, middle);
    if (diff * diff < best) search(middle + 1, hi);
  } else {
    search(middle + 1, hi);
    if (diff * diff < best) search(lo, middle);
  }
};

// The points' indices, in Z-order (Morton codes on a 1024³ grid): points that follow each other are close
const spread_bits = v => {
  v = (v | (v << 16)) & 0x030000ff;
  v = (v | (v << 8)) & 0x0300f00f;
  v = (v | (v << 4)) & 0x030c30c3;
  v = (v | (v << 2)) & 0x09249249;
  return v;
};
export const spatial_order = positions => {
  const n = Math.floor(positions.length / 3);
  const min = [Infinity, Infinity, Infinity];
  const max = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < 3 * n; i++) {
    const a = i % 3;
    if (positions[i] < min[a]) min[a] = positions[i];
    if (positions[i] > max[a]) max[a] = positions[i];
  }
  const scale = [0, 1, 2].map(a => 1023 / (max[a] - min[a] || 1));
  const codes = new Uint32Array(n);
  for (let i = 0; i < n; i++) {
    codes[i] = (spread_bits(((positions[3 * i] - min[0]) * scale[0]) | 0) << 2)
      | (spread_bits(((positions[3 * i + 1] - min[1]) * scale[1]) | 0) << 1)
      | spread_bits(((positions[3 * i + 2] - min[2]) * scale[2]) | 0);
  }
  // sorted by code: a radix sort of (code, index) pairs, 2 passes of 15 bits
  let order = new Uint32Array(n);
  for (let i = 0; i < n; i++) order[i] = i;
  let next = new Uint32Array(n);
  for (const shift of [0, 15]) {
    const counts = new Uint32Array(1 << 15);
    for (let i = 0; i < n; i++) counts[(codes[order[i]] >>> shift) & 0x7fff]++;
    let sum = 0;
    for (let b = 0; b < counts.length; b++) { const c = counts[b]; counts[b] = sum; sum += c; }
    for (let i = 0; i < n; i++) next[counts[(codes[order[i]] >>> shift) & 0x7fff]++] = order[i];
    [order, next] = [next, order];
  }
  return order;
};

// For each point of `positions` (Float32Array x y z), its distance to the nearest point of the tree.
// shift: added to the points, when the clouds have different origins (cloud.js)
export const nearest_distances = (tree, positions, shift = [0, 0, 0]) => {
  const n = Math.floor(positions.length / 3);
  const distances = new Float32Array(n);
  if (!tree.n) return distances.fill(Infinity);
  tree_points = tree.points;
  tree_axes = tree.axes;
  best_k = -1;
  for (const i of spatial_order(positions)) {
    qx = positions[3 * i] + shift[0];
    qy = positions[3 * i + 1] + shift[1];
    qz = positions[3 * i + 2] + shift[2];
    // the previous point's nearest neighbor is an upper bound, and close: we go through the points in Z-order
    best = Infinity;
    if (best_k >= 0) visit(best_k);
    search(0, tree.n);
    distances[i] = Math.sqrt(best);
  }
  tree_points = null;
  tree_axes = null;
  return distances;
};

// How far points are: quantiles from a sample, the mean and the root mean square from all
export const distance_stats = (distances, sample = 200_000) => {
  const n = distances.length;
  if (!n) return null;
  let sum = 0;
  let squares = 0;
  let finite = 0;
  for (let i = 0; i < n; i++) {
    const d = distances[i];
    if (!Number.isFinite(d)) continue;
    sum += d;
    squares += d * d;
    finite++;
  }
  if (!finite) return null;
  const every = Math.max(1, Math.floor(n / sample));
  const picked = [];
  for (let i = 0; i < n; i += every) if (Number.isFinite(distances[i])) picked.push(distances[i]);
  const sorted = Float64Array.from(picked).sort();
  const at = q => sorted[Math.min(sorted.length - 1, Math.round(q * (sorted.length - 1)))];
  let max = 0;
  for (let i = 0; i < n; i++) if (distances[i] > max && Number.isFinite(distances[i])) max = distances[i];
  return { count: finite, mean: sum / finite, rmse: Math.sqrt(squares / finite), median: at(0.5), p95: at(0.95), max };
};
