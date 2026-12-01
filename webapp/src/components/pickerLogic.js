// What the commit page header's pickers list (HeaderPickers.jsx): recent batches, a branch's commits, what users paste.
// Pure functions, tested in __tests__/pickerLogic.test.js.

// The CI's batches: labeled "default" by CI jobs. Batches from before origins were recorded count as the CI's too
export const is_ci = batch => !batch.origin || batch.origin === 'ci';

// "@alice| tune" is how `qa batch` labels local batches: their own name is what follows
export const own_label = label => (label ?? '').match(/^@[^|]+\| (.*)$/)?.[1] ?? label ?? '';

const contains = (text, words) => {
  const haystack = text.toLowerCase();
  return words.every(word => haystack.includes(word));
};

/**
 * The batches to list: without the CI's unless `show_ci`, those matching every word of `text` (in their label, project,
 * branch, commit id or message).
 */
export const filter_batches = (batches, { text = '', show_ci = false } = {}) => {
  const words = text.trim().toLowerCase().split(/\s+/).filter(Boolean);
  return (batches ?? []).filter(batch => (show_ci || !is_ci(batch)) && (!words.length || contains(
    [batch.label, batch.project, batch.commit?.branch, batch.commit?.id, batch.commit?.message].filter(Boolean).join(' '),
    words,
  )));
};

const same_commit = (a, b) => !!a && !!b && (a.startsWith(b) || b.startsWith(a));

/**
 * Where the batch already is on the page: [{key: 'new' or the reference's index, label, color}].
 * rows: the header's rows, [{key, label, color, project, commit_id, batch}]
 */
export const places_of = (batch, rows) => rows.filter(row =>
  row.project === batch.project
  && same_commit(row.commit_id, batch.commit?.id)
  && (row.batch || 'default') === batch.label);

// Runs of a batch, or of a commit's batches
const add_counts = (total, batch) => ({
  valid: total.valid + (batch.valid_outputs ?? 0),
  failed: total.failed + (batch.failed_outputs ?? 0),
  pending: total.pending + (batch.pending_outputs ?? 0),
});
const no_runs = { valid: 0, failed: 0, pending: 0 };
export const batch_counts = batch => add_counts(no_runs, batch ?? {});
export const commit_counts = commit => Object.values(commit?.batches ?? {}).reduce(add_counts, no_runs);

/**
 * What users typed or pasted in the commit picker:
 * - a commit id (or its start): {sha}
 * - a link to a commit page, e.g. http://qa/group/repo/commit/7e3b91c?reference=...: {sha, project}
 * - else a branch name (origin/ dropped): {branch}
 * - nothing: null
 */
export const parse_go = input => {
  const text = (input ?? '').trim();
  if (!text) return null;
  const link = text.match(/^(?:https?:\/\/[^/\s]+)?\/(.+?)\/commit\/([0-9a-f]{4,40})(?:[/?#]|$)/i);
  if (link) {
    let project = link[1];
    try {
      project = decodeURIComponent(project);
    } catch {
      // as is
    }
    return { sha: link[2].toLowerCase(), project };
  }
  if (/^[0-9a-f]{4,40}$/i.test(text)) return { sha: text.toLowerCase() };
  if (/\s/.test(text)) return null;
  return { branch: text.replace(/^origin\//, '') };
};

// Pasted on the page, outside a text field: a commit id or a link to a commit page opens the commit picker.
// Not words that happen to be hexadecimal ("added", "facade"): ids have 7 characters or more, with a digit.
export const pasted_commit = text => {
  const parsed = parse_go(text);
  return parsed?.sha && (parsed.project || (parsed.sha.length >= 7 && /\d/.test(parsed.sha))) ? parsed : null;
};

// The next option, for ↑ ↓ Home End PageUp PageDown, from `index` among `count`
export const next_index = (key, index, count, page = 8) => {
  if (count === 0) return -1;
  switch (key) {
    case 'ArrowDown': return index < 0 ? 0 : (index + 1) % count;
    case 'ArrowUp': return index <= 0 ? count - 1 : index - 1;
    case 'Home': return 0;
    case 'End': return count - 1;
    case 'PageDown': return Math.min(count - 1, Math.max(index, 0) + page);
    case 'PageUp': return Math.max(0, index - page);
    default: return index;
  }
};
