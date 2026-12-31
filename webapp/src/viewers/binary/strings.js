// The texts in a binary file, like `strings` does: ASCII, and UTF-16 (what Windows programs use).
const printable = byte => (byte >= 32 && byte < 127) || byte === 9;

/** [{ at, text, wide }], in the file's order. shortest: fewer characters are noise. more: there were more than `most` */
export const strings_of = (parts, { shortest = 5, most = 50_000 } = {}) => {
  const found = [];
  for (const { from, bytes } of parts) {
    let start = 0;
    const end_at = end => {
      if (end - start >= shortest) found.push({ at: from + start, text: ascii.decode(bytes.subarray(start, Math.min(end, start + 2000))), wide: false });
    };
    for (let i = 0; i < bytes.length && found.length < most; i++) {
      if (printable(bytes[i])) {
        // each character then a zero
        if (bytes[i + 1] === 0 && i - start < 2) {
          let end = i;
          while (end + 1 < bytes.length && printable(bytes[end]) && bytes[end + 1] === 0) end += 2;
          if ((end - i) / 2 >= shortest) {
            found.push({ at: from + i, text: wide.decode(bytes.subarray(i, Math.min(end, i + 4000))), wide: true });
            i = end - 1;
            start = end;
          }
        }
        continue;
      }
      end_at(i);
      start = i + 1;
    }
    if (found.length < most) end_at(bytes.length);
  }
  return { strings: found, more: found.length >= most };
};
const ascii = new TextDecoder('latin1');
const wide = new TextDecoder('utf-16le');

/** Which texts are only in one of the files: each string with `change`: 'added', 'removed' or null, in the order of the addresses */
export const compare_strings = (first, second) => {
  const count = strings => {
    const counts = new Map();
    for (const { text } of strings) counts.set(text, (counts.get(text) ?? 0) + 1);
    return counts;
  };
  const [in_first, in_second] = [count(first), count(second)];
  const spare = new Map();
  const mark = (strings, others, change) => {
    spare.clear();
    return strings.map(string => {
      const used = (spare.get(string.text) ?? 0) + 1;
      spare.set(string.text, used);
      return { ...string, change: used > (others.get(string.text) ?? 0) ? change : null };
    });
  };
  const added = mark(first, in_second, 'added');
  const removed = mark(second, in_first, 'removed').filter(({ change }) => change);
  return [...added, ...removed].sort((a, b) => a.at - b.at || (a.change === 'removed' ? -1 : 1));
};
