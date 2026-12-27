// Which output files count for bit-accuracy, like `qa check-bit-accuracy`
// (`is_bit_accurate` and `cmpmanifests` in qaboard/bit_accuracy.py, `manifests_mismatch` in backend/backend/compare.py):
// - a file is checked if its path matches one of qaboard.yaml's `bit_accuracy.patterns` (default: all files),
//   anywhere in the run's folder: `out.png` checks `out.png` and `some/folder/out.png`
// - unless its path starts with one of `bit_accuracy.ignore`, or with one of the files that change at each run.

// files that change from run to run, always ignored
export const IGNORED_FILES = ['manifest.inputs.json', 'manifest.outputs.json', 'run.json', 'log.txt', 'log.lsf.txt', 'log.attempt', 'metrics.json', 'metrics_definitions.json', 'latest_attempt.txt', 'system.series.json', '.system.series.json.', '.nfs000*'];

// Files QA-Board writes in the run's folder that have their own page, Logs: the run's log, its runner's (LSF, Dask,
// Kubernetes, why it was pending), those of its earlier attempts (LOG, RUNNER_LOGS, ATTEMPT_LOG in qaboard/attempts.py),
// and what it used of its machine (qaboard/system_metrics.py, and the file that replaces it while it's written).
// The Output files view lists them only with "Show all files", never checked for bit-accuracy.
const QABOARD_FILES = [
  /^log(\.attempt[1-9][0-9]*)?(\.(lsf|dask|k8s|pending))?\.txt$/,
  /^latest_attempt\.txt$/,
  /^system\.series\.json$/,
  /^\.system\.series\.json\./,
];
export const is_qaboard_file = path => QABOARD_FILES.some(r => r.test(path));

// The list of a run's files can't list its own hash (api/queries.js:manifestQuery adds it without one). Two runs' lists
// are the same file when they list the same files, with the same hashes: we say so with a hash that is only good for
// comparing these two. manifests: { new, reference }
export const LISTING = 'manifest.outputs.json';
const has_no_hash = manifest => !!manifest?.[LISTING] && !manifest[LISTING].md5;
const listed_files = manifest => JSON.stringify(Object.entries(manifest).filter(([path]) => path !== LISTING).sort(([a], [b]) => a < b ? -1 : a > b ? 1 : 0));
export const withListingHash = manifests => {
  if (!has_no_hash(manifests?.new) || !has_no_hash(manifests?.reference)) return manifests;
  const same = manifests.new === manifests.reference || listed_files(manifests.new) === listed_files(manifests.reference);
  const with_hash = (manifest, md5) => ({ ...manifest, [LISTING]: { ...manifest[LISTING], md5 } });
  return { ...manifests, new: with_hash(manifests.new, 'same'), reference: with_hash(manifests.reference, same ? 'same' : 'different') };
};

// The manifest without QA-Board's own files
export const withoutQaboardFiles = manifest => manifest && Object.fromEntries(Object.entries(manifest).filter(([path]) => !is_qaboard_file(path)));

const escapeRegExp = s => s.replace(/[.*+?^${}()|[\]\\/]/g, '\\$&');

// Python's fnmatch: `*` matches anything (including "/"), `?` any character, `[seq]` / `[!seq]` a character (not) in seq
export const fnmatchRegExp = pattern => {
  let re = '';
  let i = 0;
  const n = pattern.length;
  while (i < n) {
    const c = pattern[i++];
    if (c === '*') {
      re += '.*';
      while (pattern[i] === '*') i++;
    } else if (c === '?') {
      re += '.';
    } else if (c === '[') {
      let j = i;
      if (pattern[j] === '!') j++;
      if (pattern[j] === ']') j++;
      while (j < n && pattern[j] !== ']') j++;
      if (j >= n) {
        re += '\\[';
      } else {
        let set = pattern.slice(i, j);
        i = j + 1;
        const negate = set[0] === '!';
        if (negate) set = set.slice(1);
        re += `[${negate ? '^' : ''}${set.replace(/[\\\]^[]/g, '\\$&')}]`;
      }
    } else {
      re += escapeRegExp(c);
    }
  }
  try {
    return new RegExp(`^${re}$`, 's');
  } catch {
    // e.g. reversed ranges like [z-a]: Python never matches them either
    return { test: path => path === pattern };
  }
};

const asList = value => (value === undefined || value === null) ? [] : (Array.isArray(value) ? value : [value]);

// Returns a function telling whether a file (its path in the run's folder) is checked for bit-accuracy.
export const bitAccuracyChecker = bit_accuracy => {
  const configured = asList(bit_accuracy?.patterns);
  const patterns = configured.length > 0 ? configured : ['*'];
  const ignore = [...asList(bit_accuracy?.ignore), ...IGNORED_FILES];
  const included = patterns.map(p => fnmatchRegExp(`*${p}`));
  const excluded = ignore.map(i => fnmatchRegExp(`${i}*`));
  return path => !is_qaboard_file(path) && included.some(r => r.test(path)) && !excluded.some(r => r.test(path));
};

// Returns a function telling why a file isn't checked for bit-accuracy (null when it is), for people:
// the files QA-Board writes at every run, those qaboard.yaml ignores, those its patterns don't list.
export const notCheckedReason = bit_accuracy => {
  const configured = asList(bit_accuracy?.patterns);
  const included = (configured.length > 0 ? configured : ['*']).map(p => fnmatchRegExp(`*${p}`));
  const ignored = asList(bit_accuracy?.ignore).map(i => fnmatchRegExp(`${i}*`));
  const always_ignored = IGNORED_FILES.map(i => fnmatchRegExp(`${i}*`));
  return path => {
    if (path === LISTING) return "it's what is compared: it lists the run's files, with their hashes";
    if (path === 'manifest.inputs.json') return "it lists the input's files, with their hashes, and qa check-bit-accuracy compares it on its own";
    if (is_qaboard_file(path) || always_ignored.some(r => r.test(path))) return 'it changes at every run (QA-Board writes it), so it is never checked';
    if (ignored.some(r => r.test(path))) return 'qaboard.yaml ignores it (bit_accuracy.ignore)';
    if (!included.some(r => r.test(path))) return "qaboard.yaml's bit_accuracy.patterns don't list it";
    return null;
  };
};


// Our trees are in the format expected by https://blueprintjs.com/docs/#core/components/tree
// Each file node's nodeData has: match, unknown, missing_from_new, missing_from_reference (from the comparison with the
// reference). unknown: a run's manifest has no hash for the file, it may be the same or not: it never counts as the same.
// This sets on each node:
// - checked: whether bit_accuracy.patterns check the file, for folders whether they have checked files
// - differs: whether the file differs from the reference's, may differ (unknown), or is only in one run, for folders whether one of their files does
// and makes folders' match (none of their files is known to differ)/unknown/missing_from_new/missing_from_reference summarize only their checked files.
const is_different = ({ match, missing_from_new, missing_from_reference }) => !match || !!missing_from_new || !!missing_from_reference;

export const markChecked = (nodes, isChecked) => {
  (nodes ?? []).forEach(node => {
    const is_folder = node.childNodes !== undefined;
    if (!is_folder) {
      node.nodeData.checked = isChecked(node.id);
      node.nodeData.differs = is_different(node.nodeData);
      return;
    }
    markChecked(node.childNodes, isChecked);
    const checked = node.childNodes.filter(child => child.nodeData.checked);
    node.nodeData.checked = checked.length > 0;
    node.nodeData.differs = node.childNodes.some(child => child.nodeData.differs);
    node.nodeData.match = checked.every(child => child.nodeData.match || child.nodeData.unknown);
    node.nodeData.unknown = checked.some(child => child.nodeData.unknown);
    node.nodeData.missing_from_new = checked.some(child => child.nodeData.missing_from_new);
    node.nodeData.missing_from_reference = checked.some(child => child.nodeData.missing_from_reference);
  });
  return nodes;
};

// Summarizes a tree after markChecked:
// - checked: how many files are checked
// - bit_accurate: there are checked files, and all of them are in both runs with the same content.
export const bitAccuracySummary = nodes => {
  let checked = 0;
  let checked_differences = 0;
  const visit = nodes => (nodes ?? []).forEach(node => {
    if (node.childNodes !== undefined) {
      visit(node.childNodes);
    } else if (node.nodeData.checked) {
      checked += 1;
      checked_differences += node.nodeData.differs;
    }
  });
  visit(nodes);
  return {
    checked,
    bit_accurate: checked > 0 && checked_differences === 0,
  };
};
