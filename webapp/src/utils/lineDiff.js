// @ts-check
// A line diff: small and fast enough for texts of a few MB, without an editor (the web app's Monaco is several MB by
// itself). For the app of `qa mcp` (src/mcp-app/TextDiff.jsx) and for local changes (components/LocalChanges/patch.js):
// it imports nothing.

// The most edits we search for (Myers' O(ND), which remembers D² positions): past it, what's between the common
// start and end is shown as replaced
/** @typedef {"same" | "removed" | "added"} Op */
const MAX_EDITS = 1500;

// [{ op: 'same' | 'removed' | 'added', ref, new }]: lines of the reference and of the new text (indexes), in order
/** @param {string[]} ref_lines @param {string[]} new_lines @returns {Array<{ op: Op, ref: number | null, new: number | null }>} */
export function diffLines(ref_lines, new_lines) {
  // lines as numbers: comparing them is comparing integers
  const ids = new Map();
  /** @param {string} line */
  const id = line => {
    let known = ids.get(line);
    if (known === undefined) ids.set(line, known = ids.size);
    return known;
  };
  const a = Int32Array.from(ref_lines, id), b = Int32Array.from(new_lines, id);
  let start = 0;
  while (start < a.length && start < b.length && a[start] === b[start]) start++;
  let end = 0;
  while (end < a.length - start && end < b.length - start && a[a.length - 1 - end] === b[b.length - 1 - end]) end++;

  /** @type {ReturnType<typeof diffLines>} */
  const ops = [];
  for (let i = 0; i < start; i++) ops.push({ op: 'same', ref: i, new: i });
  const n = a.length - start - end, m = b.length - start - end;
  for (const [op, i, j] of middle(a.subarray(start, start + n), b.subarray(start, start + m)))
    ops.push({ op, ref: op === 'added' ? null : start + i, new: op === 'removed' ? null : start + j });
  for (let k = 0; k < end; k++) ops.push({ op: 'same', ref: a.length - end + k, new: b.length - end + k });
  return ops;
}

/** @param {Int32Array} a @param {Int32Array} b @returns {Array<[Op, number, number]>} */
function middle(a, b) {
  const n = a.length, m = b.length;
  /** @type {() => Array<[Op, number, number]>} */
  const replaced = () => [.../** @type {Array<[Op, number, number]>} */ (Array.from(a, (_, i) => ['removed', i, 0])), .../** @type {Array<[Op, number, number]>} */ (Array.from(b, (_, j) => ['added', 0, j]))];
  if (!n || !m) return replaced();
  const max = Math.min(n + m, MAX_EDITS);
  const offset = max + 1;
  let v = new Int32Array(2 * max + 3);
  const trace = [];
  for (let d = 0; d <= max; d++) {
    trace.push(v.slice(offset - d - 1, offset + d + 2));
    for (let k = -d; k <= d; k += 2) {
      let x = k === -d || (k !== d && v[offset + k - 1] < v[offset + k + 1]) ? v[offset + k + 1] : v[offset + k - 1] + 1;
      let y = x - k;
      while (x < n && y < m && a[x] === b[y]) { x++; y++; }
      v[offset + k] = x;
      if (x >= n && y >= m) return backtrack(trace, n, m, d);
    }
  }
  return replaced();
}

// trace[d]: the furthest x on the diagonals -d-1..d+1 before the step d
/** @param {Int32Array[]} trace @param {number} n @param {number} m @param {number} last @returns {Array<[Op, number, number]>} */
function backtrack(trace, n, m, last) {
  /** @type {Array<[Op, number, number]>} */
  const ops = [];
  let x = n, y = m;
  for (let d = last; d > 0; d--) {
    const v = trace[d], at = (/** @type {number} */ k) => v[k + d + 1];
    const k = x - y;
    const down = k === -d || (k !== d && at(k - 1) < at(k + 1));
    const previous_k = down ? k + 1 : k - 1;
    const previous_x = at(previous_k), previous_y = previous_x - previous_k;
    while (x > previous_x && y > previous_y) ops.push(['same', --x, --y]);
    ops.push(down ? ['added', x, --y] : ['removed', --x, y]);
  }
  while (x > 0 && y > 0) ops.push(['same', --x, --y]);
  return ops.reverse();
}

// The diff as what the viewer shows: hunks of changes with `context` lines around, and the unchanged lines between
// them folded: [{ fold: [first, last] }  |  { rows: [{ op, ref, new }] }]
/**
 * @template {{ op: Op }} Row
 * @param {Row[]} ops
 * @returns {Array<{ rows: Row[], fold?: undefined } | { fold: [number, number], rows?: undefined }>}
 */
export function folded(ops, context = 3) {
  const keep = new Uint8Array(ops.length);
  ops.forEach((o, i) => {
    if (o.op === 'same') return;
    for (let k = Math.max(0, i - context); k <= Math.min(ops.length - 1, i + context); k++) keep[k] = 1;
  });
  /** @type {Array<{ rows: Row[], fold?: undefined } | { fold: [number, number], rows?: undefined }>} */
  const blocks = [];
  let i = 0;
  while (i < ops.length) {
    let j = i;
    while (j < ops.length && keep[j] === keep[i]) j++;
    blocks.push(keep[i] ? { rows: ops.slice(i, j) } : { fold: [i, j - 1] });
    i = j;
  }
  return blocks;
}

// Side by side: the removed lines of a change next to the added ones
/**
 * @template {{ op: Op }} Row
 * @param {Row[]} rows
 * @returns {Array<{ left?: Row, right?: Row }>}
 */
export function paired(rows) {
  const pairs = [];
  let i = 0;
  while (i < rows.length) {
    if (rows[i].op === 'same') { pairs.push({ left: rows[i], right: rows[i] }); i++; continue; }
    const removed = /** @type {Row[]} */ ([]), added = /** @type {Row[]} */ ([]);
    while (i < rows.length && rows[i].op !== 'same') { (rows[i].op === 'removed' ? removed : added).push(rows[i]); i++; }
    for (let k = 0; k < Math.max(removed.length, added.length); k++) pairs.push({ left: removed[k], right: added[k] });
  }
  return pairs;
}

// Where two lines differ: [common start, differing middle, common end] of each
/** @param {string} before @param {string} after */
export function changedPart(before, after) {
  let start = 0;
  const most = Math.min(before.length, after.length);
  while (start < most && before[start] === after[start]) start++;
  let end = 0;
  while (end < most - start && before[before.length - 1 - end] === after[after.length - 1 - end]) end++;
  return { start, end };
}
