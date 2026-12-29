// What a patch changes, for people: its files, the ones that matter first, a few lines of them, and what differs between two
// patches ("what did I change between these two experiments?"). Pure: from the text of the patches runs save
// (.qaboard/local-changes.patch, qaboard/local_changes.py), without the files themselves.
import { changedPart, diffLines, folded } from "../../utils/lineDiff";

const NO_NEWLINE = ' ⊘ no newline at the end of the file';

// git quotes the paths that aren't ASCII: "a/caf\303\251.py", bytes in octal
const unquoted = path => {
  if (!path.startsWith('"')) return path;
  const escapes = { n: 10, t: 9, r: 13, a: 7, b: 8, f: 12, v: 11 };
  const bytes = [];
  for (const [, octal, escaped, plain] of path.slice(1, -1).matchAll(/\\([0-7]{3})|\\(.)|([^\\]+)/gs)) {
    if (octal) bytes.push(parseInt(octal, 8));
    else if (escaped) bytes.push(escapes[escaped] ?? escaped.charCodeAt(0));
    else bytes.push(...new TextEncoder().encode(plain));
  }
  return new TextDecoder().decode(new Uint8Array(bytes));
};

// "diff --git a/src/a.py b/src/a.py": the same path twice (renames are deletions and additions), so it is the second half,
// even when it has spaces
const header_path = line => {
  const rest = line.slice('diff --git '.length).replace(/\r$/, '');
  const half = (rest.length - 1) / 2;
  const b = unquoted(Number.isInteger(half) && rest[half] === ' ' ? rest.slice(half + 1) : rest.slice(rest.lastIndexOf(' b/') + 1));
  return b.startsWith('b/') ? b.slice(2) : b;
};

// The files of a patch, in its order: [{ path, status: 'A' | 'D' | 'M', binary, old, new, added, deleted, hunks }]
// old, new: the start of the ids of the file's contents before and after, as git knows them.
// hunks: [{ start, new_start, length, lines: [[' ' | '+' | '-', text]] }], start and length in the file before.
export const parse_patch = text => {
  const files = [];
  let file = null, hunk = null, left_old = 0, left_new = 0;
  for (const line of String(text ?? '').split('\n')) {
    // how many lines a hunk has says where it ends: a removed "-- a" is written "--- a", like a header
    if (hunk && (left_old > 0 || left_new > 0) && (line === '' || line === '\r' || ' +-'.includes(line[0]))) {
      const op = ' +-'.includes(line[0]) && line ? line[0] : ' ';
      hunk.lines.push([op, line.slice(1)]);
      if (op !== '+') left_old -= 1;
      if (op !== '-') left_new -= 1;
      if (op === '+') file.added += 1;
      if (op === '-') file.deleted += 1;
      continue;
    }
    if (line.startsWith('diff --git ')) {
      file = { path: header_path(line), status: 'M', binary: false, old: null, new: null, added: 0, deleted: 0, hunks: [] };
      hunk = null;
      files.push(file);
      continue;
    }
    if (!file) continue;
    let match;
    if (line.startsWith('\\')) {
      const last = hunk?.lines.at(-1);
      if (last) last[1] += NO_NEWLINE;
    } else if ((match = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(line))) {
      left_old = Number(match[2] ?? 1);
      left_new = Number(match[4] ?? 1);
      // "-12,0": after line 12
      hunk = { start: Number(match[1]) + (left_old === 0 ? 1 : 0), new_start: Number(match[3]) + (left_new === 0 ? 1 : 0), length: left_old, lines: [] };
      file.hunks.push(hunk);
    } else if (!hunk) {
      if ((match = /^index ([0-9a-f]+)\.\.([0-9a-f]+)/.exec(line))) [, file.old, file.new] = match;
      else if (line.startsWith('new file')) file.status = 'A';
      else if (line.startsWith('deleted file')) file.status = 'D';
      else if (line.startsWith('Binary files') || line.startsWith('GIT binary patch')) file.binary = true;
    }
  }
  return files;
};


const CODE = /\.(py|pyx|c|cc|cpp|cxx|h|hh|hpp|hxx|inl|cu|cl|rs|go|java|kt|scala|js|jsx|mjs|ts|tsx|vue|m|mm|swift|cs|rb|php|lua|r|jl|sh|bash|cmake|sql|v|sv|vhd|proto|glsl|comp|frag|vert)$/i;
const CONFIG = /\.(ya?ml|toml|ini|cfg|conf|json|json5|gin|xml|env|properties)$|(^|\/)(Makefile|Dockerfile|CMakeLists\.txt|requirements[^/]*\.txt)$/i;
const TESTS = /(^|\/)(tests?|__tests__|spec)\/|(^|\/)test_[^/]*$|_test\.\w+$|\.(test|spec)\.\w+$/i;
const LOCK = /(^|\/)([^/]*[-_.]lock(\.json|\.ya?ml)?|go\.sum|npm-shrinkwrap\.json)$/i;
const GENERATED = /\.(min\.\w+|map|snap)$|_pb2(_grpc)?\.pyi?$|\.pb\.\w+$|(^|\/)(dist|build|generated|vendor|third_party|node_modules)\//i;
const DATA = /\.(csv|tsv|jsonl|txt|log|npy|npz|parquet|svg)$/i;
// a configuration with more changes than this is data someone regenerated
const LARGE_CONFIG = 200;

const is_whitespace_only = file => {
  if (file.hunks.length === 0) return false;
  const without = op => file.hunks.flatMap(hunk => hunk.lines).filter(line => line[0] === op).map(line => line[1]).join('').replace(/\s/g, '');
  return file.status === 'M' && without('+') === without('-');
};

// What a file is, and how much its changes say of a result: the lowest rank first. { rank, name: null for code }
// From rank 3, they are named, not shown: they rarely change what a run computes.
export const SHOWN_RANKS = 3;
export const file_kind = (file, { script } = {}) => {
  const { path } = file;
  if (file.binary) return { rank: 7, name: 'binary' };
  if (script && (path === script || path.endsWith(`/${script}`) || script.endsWith(`/${path}`))) return { rank: 0, name: "the run's script" };
  if (LOCK.test(path)) return { rank: 6, name: 'lock file' };
  if (GENERATED.test(path)) return { rank: 6, name: 'generated' };
  if (is_whitespace_only(file)) return { rank: 4, name: 'only spaces' };
  if (/\.ipynb$/i.test(path)) return { rank: 3, name: 'notebook' };
  if (/\.(md|rst|adoc)$/i.test(path)) return { rank: 3, name: 'documentation' };
  if (TESTS.test(path)) return { rank: 2, name: 'test' };
  if (CONFIG.test(path)) return file.added + file.deleted > LARGE_CONFIG ? { rank: 5, name: 'data' } : { rank: 1, name: null };
  if (DATA.test(path)) return { rank: 5, name: 'data' };
  if (CODE.test(path)) return { rank: 1, name: null };
  return { rank: 2, name: null };
};

// The files that explain a result first: the run's script, code and configurations. Then what existed before new files (often
// scratch files), then the most changed. Works on the patch's files, and on those runs list (data.local_changes.files)
export const by_relevance = (files, { script } = {}) => files
  .map(file => ({ hunks: [], ...file, added: file.added ?? 0, deleted: file.deleted ?? 0 }))
  .map(file => ({ ...file, kind: file_kind(file, { script }) }))
  .sort((a, b) => a.kind.rank - b.kind.rank
    || is_new(a) - is_new(b)
    || (b.added + b.deleted) - (a.added + a.deleted)
    || a.path.localeCompare(b.path));
const is_new = file => Number(file.status === 'A' || file.status === '?');


// A file's changes, as rows to show: blocks of [{ op: 'same' | 'removed' | 'added', text, old, new }] (line numbers), one per hunk
const OPS = { ' ': 'same', '-': 'removed', '+': 'added' };
export const file_blocks = file => file.hunks.map(hunk => {
  let old = hunk.start, now = hunk.new_start;
  return hunk.lines.map(([op, text]) => ({ op: OPS[op], text, old: op === '+' ? null : old++, new: op === '-' ? null : now++ }));
});

// What two patches of the same file leave different, from the patches alone: outside of their hunks, both files are the one
// they start from. For each region either touches, both sides are rebuilt then compared: exact.
// a, b: files of parse_patch, or null when a patch doesn't change the file
const compared_blocks = (a, b) => {
  const hunks = [...(a?.hunks ?? []), ...(b?.hunks ?? [])];
  const regions = [];
  for (const [start, end] of hunks.map(hunk => [hunk.start, hunk.start + hunk.length]).sort((x, y) => x[0] - y[0])) {
    const last = regions.at(-1);
    if (last && start <= last[1]) last[1] = Math.max(last[1], end);
    else regions.push([start, end]);
  }
  const blocks = [];
  for (const [start, end] of regions) {
    const inside = file => (file?.hunks ?? []).filter(hunk => hunk.start >= start && hunk.start + hunk.length <= end);
    const base = new Map();
    for (const hunk of [...inside(a), ...inside(b)]) {
      let n = hunk.start;
      for (const [op, text] of hunk.lines) if (op !== '+') base.set(n++, text);
    }
    const side = file => {
      const lines = [];
      let n = start;
      for (const hunk of inside(file)) {
        while (n < hunk.start) lines.push(base.get(n++));
        for (const [op, text] of hunk.lines) {
          if (op !== '-') lines.push(text);
          if (op !== '+') n++;
        }
      }
      while (n < end) lines.push(base.get(n++));
      // the region's first line in this side's file: the hunks before moved it
      const moved = (file?.hunks ?? []).filter(hunk => hunk.start + hunk.length <= start && !inside(file).includes(hunk))
        .reduce((sum, hunk) => sum + hunk.lines.filter(([op]) => op !== '-').length - hunk.length, 0);
      return { lines, first: start + moved };
    };
    const before = side(a), after = side(b);
    for (const block of folded(diffLines(before.lines, after.lines)))
      if (block.rows) blocks.push(block.rows.map(({ op, ref, new: now }) => ({
        op, text: op === 'added' ? after.lines[now] : before.lines[ref],
        old: ref === null ? null : before.first + ref, new: now === null ? null : after.first + now,
      })));
  }
  return blocks;
};

// ids are abbreviated, maybe not to the same length
const same_id = (a, b) => !!a && !!b && (a.startsWith(b) || b.startsWith(a));

// From the code of patch `a` to the code of patch `b`: { files, same }.
// - files: those that differ, by relevance: { path, kind, change, added, deleted, blocks }, with
//   change: 'both' (each changed it, differently), 'only_a', 'only_b';
//   separate: true when we can't compare them line by line, as they start from other versions of the file (other commits):
//   then blocks_a and blocks_b are what each changed.
// - same: the paths both changed in the same way.
// same_commit: both patches start from the same commit
export const compare_patches = (a, b, { same_commit, script } = {}) => {
  const by_path = [new Map(a.map(file => [file.path, file])), new Map(b.map(file => [file.path, file]))];
  const same = [], files = [];
  for (const path of new Set([...by_path[0].keys(), ...by_path[1].keys()])) {
    const [file_a, file_b] = by_path.map(files => files.get(path) ?? null);
    // the same contents, wherever they started from. Deleted in both: the same too
    if (file_a && file_b && same_id(file_a.new, file_b.new)) {
      same.push(path);
      continue;
    }
    const change = !file_a ? 'only_b' : !file_b ? 'only_a' : 'both';
    const binary = !!(file_a?.binary || file_b?.binary);
    const separate = !binary && !(file_a && file_b ? same_id(file_a.old, file_b.old) || same_commit : same_commit);
    const compared = { path, change, binary, separate, status: 'M', hunks: (file_b ?? file_a).hunks };
    if (separate || binary) {
      const count = key => (file_a?.[key] ?? 0) + (file_b?.[key] ?? 0);
      files.push({ ...compared, added: count('added'), deleted: count('deleted'), blocks: [], blocks_a: file_a ? file_blocks(file_a) : [], blocks_b: file_b ? file_blocks(file_b) : [] });
      continue;
    }
    const blocks = compared_blocks(file_a, file_b);
    const count = op => blocks.flat().filter(row => row.op === op).length;
    files.push({ ...compared, blocks, added: count('added'), deleted: count('removed') });
  }
  return { files: by_relevance(files, { script }), same: same.sort() };
};


// The first lines to show of files sorted by relevance, and what is left to say: { shown, others }.
// shown: [{ ...file, blocks, hidden: how many changed lines aren't there }]. others: the files only named.
// `lines`: over all the files; `per_file`: at most, of one
const is_change = row => row.op !== 'same';
export const excerpt = (files, { max_files = 3, per_file = 12, lines = 24 } = {}) => {
  const shown = [], others = [];
  let left = lines;
  for (const file of files) {
    const all = file.blocks ?? file_blocks(file);
    // a file someone can't read in the lines left is only named
    if (file.kind.rank >= SHOWN_RANKS || file.separate || shown.length >= max_files || left < 3 || all.length === 0) {
      others.push(file);
      continue;
    }
    const blocks = [];
    let room = Math.min(per_file, left);
    for (const block of all) {
      if (room <= 0) break;
      // one line of context around the changes is enough to see where they are
      const first = Math.max(0, block.findIndex(is_change) - 1);
      const last = Math.min(block.length, block.findLastIndex(is_change) + 2);
      const rows = block.slice(first, last).slice(0, room);
      if (!rows.some(is_change)) break;
      blocks.push(rows);
      room -= rows.length;
      left -= rows.length;
    }
    const count = blocks => blocks.flat().filter(is_change).length;
    shown.push({ ...file, blocks, hidden: count(all) - count(blocks) });
  }
  return { shown, others };
};


// Where a line changed, in whole words and numbers: 0.25 → 0.5 rather than its "2"
const WORD = /[\w.]/;
export const edited_part = (text, other) => {
  let { start, end } = changedPart(text, other);
  while (start > 0 && WORD.test(text[start - 1]) && (WORD.test(text[start] ?? '') || WORD.test(other[start] ?? ''))) start--;
  while (end > 0 && WORD.test(text[text.length - end]) && (WORD.test(text[text.length - end - 1] ?? '') || WORD.test(other[other.length - end - 1] ?? ''))) end--;
  return { start, end };
};
