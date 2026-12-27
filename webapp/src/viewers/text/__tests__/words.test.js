import { describe, expect, it } from 'vitest';

import { align_words, compare_to_truth, words_of } from '../words';

// "the cat sat" / "the [hat>cat] sat [+now]": what was written > the truth's, + for extra words, - for missing ones
const written = segments => segments.map(({ text, wrote, truth, spaced }) => (spaced ? ' ' : '') + (text ?? `[${wrote}>${truth}]`)).join('');
const compare = (truth, text, reference) => compare_to_truth(truth, { new: text, reference });

describe('words_of', () => {
  it('splits at spaces, like the word error rate, and each character of languages without them', () => {
    expect(words_of("Don't stop,\n now").map(({ word, line }) => [word, line])).toEqual([["Don't", 0], ['stop,', 0], ['now', 1]]);
    expect(words_of('東京 station').map(({ word }) => word)).toEqual(['東', '京', 'station']);
    expect(words_of('')).toEqual([]);
  });
});

describe('align_words', () => {
  const distance = (a, b, options) => align_words(a.split(' '), b.split(' '), options)?.filter(({ op }) => op !== 'same').length;
  it('makes the fewest changes', () => {
    expect(distance('a b c d', 'a x c d')).toBe(1);
    expect(distance('a b c d', 'a c d e')).toBe(2);
    expect(distance('k i t t e n', 's i t t i n g')).toBe(3);
  });

  it('is exact on long texts, however far apart they are', () => {
    // against the plain algorithm
    const plain = (a, b) => {
      let row = b.map((_, j) => j + 1);
      row.unshift(0);
      for (let i = 1; i <= a.length; i++) {
        const next = [i];
        for (let j = 1; j <= b.length; j++) next.push(Math.min(row[j] + 1, next[j - 1] + 1, row[j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1)));
        row = next;
      }
      return row[b.length];
    };
    let seed = 1;
    const random = n => (seed = (seed * 48271) % 2147483647) % n;
    for (const [length, wrong] of [[300, 5], [300, 80], [120, 100]]) {
      const a = Array.from({ length }, () => `${random(20)}`);
      const b = a.flatMap(word => random(100) < wrong ? [[], ['x'], [word, 'y']][random(3)] : [word]);
      const steps = align_words(a, b);
      expect(steps.filter(({ op }) => op !== 'same')).toHaveLength(plain(a, b));
      // every word is there, once, in order
      expect(steps.filter(({ op }) => op !== 'extra').map(({ i }) => i)).toEqual(a.map((_, i) => i));
      expect(steps.filter(({ op }) => op !== 'missing').map(({ j }) => j)).toEqual(b.map((_, j) => j));
    }
  });

  it('gives up on texts too long and too different', () => {
    expect(distance('a b c d', 'e f g h', { max_cells: 5 })).toBeUndefined();
  });
});

describe('compare_to_truth', () => {
  it('shows what is wrong, missing and extra', () => {
    const { words, sides, lines } = compare('the cat sat on the mat', 'the hat sat the mat now');
    expect(words).toBe(6);
    expect(sides).toEqual({ new: { errors: 3, only: 3 } });
    expect(written(lines[0].new)).toBe('the [hat>cat] sat [>on] the mat [now>]');
  });

  it('tells the errors that one version makes and the other does not', () => {
    const { sides, lines } = compare('one two three four five', 'one too tree four five', 'one to three four fife');
    // both are wrong at "two", whatever they wrote
    expect(sides).toEqual({ new: { errors: 2, only: 1 }, reference: { errors: 2, only: 1 } });
    expect(lines[0].new.filter(s => s.only)).toMatchObject([{ wrote: 'tree', truth: 'three' }]);
    expect(lines[0].reference.filter(s => s.only)).toMatchObject([{ wrote: 'fife', truth: 'five' }]);
  });

  it("follows the ground truth's lines, wherever the versions break theirs", () => {
    const { lines } = compare('Total 12.50\n\nThank you', 'Total\n12.80 Thank you');
    expect(lines.map(({ line, new: segments }) => [line, written(segments)])).toEqual([[0, 'Total [12.80>12.50]'], [2, 'Thank you']]);
    expect(compare('東京都', '東京部').lines[0].new.map(s => s.text ?? s.wrote)).toEqual(['東京', '部']);
  });

  it('reads empty texts', () => {
    expect(compare('', 'made up').sides.new.errors).toBe(2);
    expect(compare('two words', '').sides.new.errors).toBe(2);
    expect(compare('', '').sides.new.errors).toBe(0);
  });
});
