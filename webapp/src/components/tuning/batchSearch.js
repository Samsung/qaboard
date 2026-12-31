// Finding batches by name as people type, for Run tests / tuning's field (BatchPicker.jsx).

/** Whether a name is a pattern (`night-*`), that `qa batch` matches against the batches' names */
export const is_pattern = name => /[*?[]/.test(name);

/** The names a pattern matches: "*" any characters, "?" one, "[ab]" one of them */
export const pattern_matches = (pattern, names) => {
  const source = String(pattern).replace(/[.+^${}()|\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.');
  let regex;
  try { regex = new RegExp(`^${source}$`); } catch { return []; }
  return names.filter(name => regex.test(name));
};

const starts_word = (name, index) => index === 0 || /[-_./ ]/.test(name[index - 1]);

/**
 * How well a name matches what was typed: null, or {score, ranges: the [start, end) parts to highlight}.
 * The typed text in one piece wins (at the start, then at the start of a word, then anywhere), then the starts
 * of its words ("nin" finds night-indoor).
 */
export const match_name = (name, query) => {
  const text = String(name).toLowerCase();
  const typed = String(query ?? '').trim().toLowerCase();
  if (!typed) return { score: 0, ranges: [] };
  const index = text.indexOf(typed);
  if (index >= 0) {
    // a later occurrence at the start of a word beats an earlier one inside a word
    let at = index;
    for (let i = index; i >= 0 && !starts_word(text, at); i = text.indexOf(typed, i + 1)) if (starts_word(text, i)) at = i;
    const score = at === 0 ? (text.length === typed.length ? 1000 : 900) : starts_word(text, at) ? 700 : 500;
    return { score: score - Math.min(at, 99) - Math.min(text.length, 99) / 100, ranges: [[at, at + typed.length]] };
  }
  // the starts of its words: "nin" finds night-indoor, "hdr" doesn't (its letters are there, but that's noise)
  const letters = typed.replace(/\s+/g, '');
  const starts = [...text].map((_, i) => i).filter(i => starts_word(text, i));
  const pieces = (from_word, done) => {
    if (done === letters.length) return [];
    for (let w = from_word; w < starts.length; w++) {
      const start = starts[w];
      const limit = (starts[w + 1] ?? text.length) - start;
      let length = 0;
      while (length < limit && done + length < letters.length && text[start + length] === letters[done + length]) length++;
      // the longest piece first, then shorter ones if the rest doesn't fit
      for (; length > 0; length--) {
        const rest = pieces(w + 1, done + length);
        if (rest) return [[start, start + length], ...rest];
      }
    }
    return null;
  };
  const ranges = pieces(0, 0);
  if (!ranges) return null;
  // fewer, longer pieces are better matches
  return { score: 300 - 20 * ranges.length - Math.min(text.length, 99) / 100, ranges };
};

/** A name cut where it matched: [{text, matched}] */
export const highlight_parts = (name, ranges = []) => {
  const parts = [];
  let at = 0;
  for (const [start, end] of ranges) {
    if (start > at) parts.push({ text: name.slice(at, start), matched: false });
    parts.push({ text: name.slice(start, end), matched: true });
    at = end;
  }
  if (at < name.length) parts.push({ text: name.slice(at), matched: false });
  return parts;
};

// How many letters to add, remove or change to turn a name into another
const distance = (a, b) => {
  let row = Array.from({ length: b.length + 1 }, (_, i) => i);
  for (let i = 1; i <= a.length; i++) {
    const next = [i];
    for (let j = 1; j <= b.length; j++) next[j] = Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
    row = next;
  }
  return row[b.length];
};

/** The name people likely meant by one the list doesn't have: a typo or two away ("nighly" => "nightly"), or undefined */
export const closest_name = (name, names) => {
  const typed = String(name).toLowerCase();
  const allowed = typed.length <= 4 ? 1 : 2;
  return names
    // (at least as many changes as letters more or less: lists of parameters have thousands of names)
    .filter(candidate => candidate !== name && Math.abs(candidate.length - typed.length) <= allowed)
    .map(candidate => ({ candidate, d: distance(typed, candidate.toLowerCase()) }))
    .filter(({ d }) => d <= allowed)
    .sort((a, b) => a.d - b.d)[0]?.candidate;
};
