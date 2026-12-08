// Short labels for long parameter values (command lines, paths, JSON), the same in every view of a tuning: By
// parameters' pickers, the Parameters table, the plots' axes and the parallel coordinates, so that people can match
// them. Pure, without the app: the parallel coordinates' playground uses it too.

// Values are split into words after spaces and path separators: "--crop 0,0 ", "/data/", "scene_01/"
const WORDS = /(?<=[\s/\\])/;
// a word that names the next one: a flag ("--crop "), a key ("\"lr\": ", "gain= ")
const is_key = word => /^-|[:=]\s*$/.test(word);
// cut in the middle, keeping how it starts and ends
const cut = (text, max) => text.length <= max ? text : `${text.slice(0, Math.ceil(max / 2) - 1)}…${text.slice(-(Math.floor(max / 2)))}`;

/**
 * Labels for long values that tell them apart. Short values stay as they are. Of long ones, the words they all start
 * and end with are left out, but the flag or key of the first word that differs: "…--crop 0,0,64,48 …",
 * "…/scene_0001/…", "…\"lr\": 0.01, …". What remains is cut around where the values differ if still longer than `max`
 * ("…\"lr\":0.01,\"augment\":tr…"), or in the middle if they differ from their first character.
 * The labels depend on every value given: give all the values of a parameter, not only those shown.
 */
export const distinct_texts = (texts, max = 24) => {
  if (texts.every(t => t.length <= max)) return texts;
  if (new Set(texts).size < 2) return texts.map(t => cut(t, max));
  const words = texts.map(t => t.split(WORDS));
  // every value keeps at least a word
  const shortest = Math.min(...words.map(w => w.length));
  let start = 0;
  while (start < shortest - 1 && words.every(w => w[start] === words[0][start])) start += 1;
  if (start > 0 && is_key(words[0][start - 1])) start -= 1;
  const rest = Math.min(...words.map(w => w.length - start));
  let end = 0;
  while (end < rest - 1 && words.every(w => w[w.length - 1 - end] === words[0][words[0].length - 1 - end])) end += 1;
  const middles = words.map(w => w.slice(start, w.length - end).join(''));

  // where they start to differ
  let differ = 0;
  while (middles.every(m => differ < m.length && m[differ] === middles[0][differ])) differ += 1;
  const shorten = middle => {
    if (middle.length <= max) return { text: middle, head: false, tail: false };
    if (differ === 0) return { text: cut(middle, max), head: false, tail: false };
    const room = max - 2;
    // from the start of the key or item that differs: "\"lr\":0.01" rather than "r\":0.01"
    const item = Math.max(...[',', '{', '[', '(', ';', '&'].map(c => middle.lastIndexOf(c, differ - 1))) + 1;
    const from = Math.max(0, Math.min(item > 0 && differ - item < max / 2 ? item : differ - Math.floor(max / 4), middle.length - room));
    return { text: middle.slice(from, from + room), head: from > 0, tail: from + room < middle.length };
  };
  // "…/" before a path's end, " …" after a word
  const left = start > 0 ? `…${/[/\\]$/.test(words[0][start - 1]) ? words[0][start - 1].slice(-1) : ''}` : '';
  const labels = middles.map(middle => {
    const { text, head, tail } = shorten(middle);
    const before = head ? '…' : left;
    if (tail) return `${before}${text}…`;
    if (end === 0) return `${before}${text}`;
    return /\s$/.test(text) ? `${before}${text.trimEnd()} …` : `${before}${text}…`;
  });
  // labels must tell values apart: else, how each value starts and ends
  return new Set(labels).size === new Set(texts).size ? labels : texts.map(t => cut(t, max));
};

/**
 * A long value on lines of at most `width` characters, cut after separators where it can, for Plotly's hovers: they
 * don't wrap, and the plot clips them.
 */
export const hover_lines = (text, width = 40) => {
  const lines = [];
  let rest = String(text);
  while (rest.length > width) {
    const after = Math.max(...['/', '\\', ' ', ','].map(c => rest.lastIndexOf(c, width - 1)));
    const at = after >= width / 2 ? after + 1 : width;
    lines.push(rest.slice(0, at));
    rest = rest.slice(at);
  }
  return [...lines, rest].join('<br>');
};
