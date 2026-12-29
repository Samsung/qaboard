// A text against its ground truth, word by word: a transcript, the text read in a scan, a translation. The same words
// as the usual word error rate (WER): what's between spaces, with its case and punctuation, and the fewest words to
// change, add or remove. Languages written without spaces (Chinese, Japanese, Thai...) count each character.
//
// It isn't the diff of transcript/diff.js, which shows what changed between two versions: here one side is right, and
// what matters is which errors one version makes and the other doesn't.

// '々' and 'ー' repeat or lengthen the character before them. Marks (Thai vowels) go with theirs
const WORDS = /[\p{sc=Han}\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Thai}\p{sc=Lao}\p{sc=Khmer}\p{sc=Myanmar}々ー]\p{M}*|[^\s\p{sc=Han}\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Thai}\p{sc=Lao}\p{sc=Khmer}\p{sc=Myanmar}々ー]+/gu;

// => [{ word, line, spaced: whether there's a space, or a new line, before it }], line: from 0
export const words_of = text => text.split(/\r\n|\r|\n/).flatMap((content, line) =>
  Array.from(content.matchAll(WORDS), ({ 0: word, index }) => ({ word, line, spaced: index > 0 ? /\s/.test(content[index - 1]) : line > 0 })));

// Beyond, comparing takes seconds, and texts that different have nothing to show word by word
const MAX_CELLS = 4e7;
const [DIAGONAL, MISSING, EXTRA] = [0, 1, 2];

// The fewest steps from `truth` to `words` (strings): [{ op, i, j }] in order. i: in the truth, j: in the words.
//   same, wrong (j instead of i), missing (i isn't there), extra (j, before i)
// null when the texts are too long and too different
export function align_words(truth, words, { max_cells = MAX_CELLS } = {}) {
  let start = 0;
  while (start < truth.length && start < words.length && truth[start] === words[start]) start++;
  let end = 0;
  while (end < truth.length - start && end < words.length - start && truth[truth.length - 1 - end] === words[words.length - 1 - end]) end++;
  const n = truth.length - start - end, m = words.length - start - end;

  // numbers compare faster than words
  const ids = new Map();
  const number = word => ids.get(word) ?? (ids.set(word, ids.size), ids.size - 1);
  const a = Int32Array.from({ length: n }, (_, i) => number(truth[start + i]));
  const b = Int32Array.from({ length: m }, (_, j) => number(words[start + j]));

  // Levenshtein's distance, only within `band` of the diagonal: exact when the distance is at most the band
  let band = Math.max(16, 2 * Math.abs(n - m)), steps;
  const widest = Math.max(n, m);
  for (;; band *= 2) {
    band = Math.min(band, widest);
    const width = 2 * band + 1;
    if ((n + 1) * width > max_cells) return null;
    steps = new Uint8Array((n + 1) * width);
    let previous = new Int32Array(width).fill(1e9), current = new Int32Array(width);
    for (let i = 0; i <= n; i++) {
      current.fill(1e9);
      for (let k = Math.max(0, band - i); k < width; k++) {
        const j = i + k - band;
        if (j > m) break;
        if (i === 0 && j === 0) { current[k] = 0; continue; }
        let cost = 1e9, step = DIAGONAL;
        if (i > 0 && j > 0) cost = previous[k] + (a[i - 1] === b[j - 1] ? 0 : 1);
        if (i > 0 && k + 1 < width && previous[k + 1] + 1 < cost) { cost = previous[k + 1] + 1; step = MISSING; }
        if (j > 0 && k > 0 && current[k - 1] + 1 < cost) { cost = current[k - 1] + 1; step = EXTRA; }
        current[k] = cost;
        steps[i * width + k] = step;
      }
      [previous, current] = [current, previous];
    }
    if (previous[m - n + band] <= band || band === widest) break;
  }

  const middle = [];
  for (let i = n, j = m; i > 0 || j > 0;) {
    const step = steps[i * (2 * band + 1) + j - i + band];
    if (step === DIAGONAL) { i--; j--; middle.push({ op: a[i] === b[j] ? 'same' : 'wrong', i: start + i, j: start + j }); }
    else if (step === MISSING) { i--; middle.push({ op: 'missing', i: start + i }); }
    else { j--; middle.push({ op: 'extra', i: start + i, j: start + j }); }
  }
  const same = (length, i0, j0) => Array.from({ length }, (_, k) => ({ op: 'same', i: i0 + k, j: j0 + k }));
  return [...same(start, 0, 0), ...middle.reverse(), ...same(end, start + n, start + m)];
}

// Where an error is in the truth: at a word, or before it for extra words. Two versions make the same error when both
// are wrong there, whatever they wrote
const place = ({ op, i }) => op === 'extra' ? `+${i}` : `${i}`;
const text_of = words => words.map(({ word, spaced }, k) => k > 0 && spaced ? ` ${word}` : word).join('');

// The texts of versions ({ new, reference }, undefined for those that aren't there) against the truth's:
// { words: how many the truth has,
//   sides: { [side]: { errors, only: those the other version doesn't make (all of them without one) } },
//   lines: the truth's that have words: [{ line, [side]: [segment] }] }
// segments, in order: { text } for what's right, { wrote, truth, only } for errors next to each other. `spaced`: a
// space comes before it. null when the texts are too long and too different.
export function compare_to_truth(truth_text, texts, options) {
  const truth = words_of(truth_text);
  const names = Object.keys(texts).filter(side => typeof texts[side] === 'string');
  const versions = {};
  for (const side of names) {
    const words = words_of(texts[side]);
    const steps = align_words(truth.map(({ word }) => word), words.map(({ word }) => word), options);
    if (!steps) return null;
    versions[side] = { words, steps, places: new Set(steps.filter(({ op }) => op !== 'same').map(place)) };
  }

  const line_numbers = [...new Set(truth.map(({ line }) => line))];
  if (line_numbers.length === 0) line_numbers.push(0);
  const lines = new Map(line_numbers.map(line => [line, { line, ...Object.fromEntries(names.map(side => [side, []])) }]));
  const sides = {};
  for (const side of names) {
    const { words, steps } = versions[side];
    const others = names.filter(name => name !== side).map(name => versions[name].places);
    sides[side] = { errors: 0, only: 0 };
    let last, last_line;
    for (const step of steps) {
      const right = truth[step.i];
      // extra words go with the word before them
      const { line } = (step.op === 'extra' ? truth[step.i - 1] ?? right : right) ?? { line: line_numbers[0] };
      const same = step.op === 'same';
      const only = !same && others.every(places => !places.has(place(step)));
      if (!same) sides[side].errors++;
      if (only) sides[side].only++;
      if (!last || line !== last_line || last.same !== same || last.only !== only) {
        last = { same, only, wrote: [], truth: [] };
        last_line = line;
        lines.get(line)[side].push(last);
      }
      if (step.j !== undefined) last.wrote.push(words[step.j]);
      if (!same && step.op !== 'extra') last.truth.push(right);
    }
    for (const row of lines.values())
      row[side] = row[side].map(({ same, only, wrote, truth: expected }, k) => {
        const { spaced: after_space } = wrote[0] ?? expected[0];
        const spaced = k > 0 && after_space;
        return same ? { text: text_of(wrote), spaced } : { wrote: text_of(wrote), truth: text_of(expected), only, spaced };
      });
  }
  return { words: truth.length, sides, lines: [...lines.values()] };
}
