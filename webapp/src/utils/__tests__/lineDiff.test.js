/**
 * The text viewer's line diff. Run with: cd webapp && npm test -- mcp-app
 */
import { describe, expect, it } from 'vitest';
import { changedPart, diffLines, folded, paired } from '../lineDiff';

const show = (ref, now) => diffLines(ref, now).map(o => `${{ same: ' ', removed: '-', added: '+' }[o.op]}${o.op === 'added' ? now[o.new] : ref[o.ref]}`);
// applying the diff to the reference gives the new text, and the other way around
const check = (ref, now) => {
  const ops = diffLines(ref, now);
  expect(ops.filter(o => o.op !== 'added').map(o => ref[o.ref])).toEqual(ref);
  expect(ops.filter(o => o.op !== 'removed').map(o => now[o.new])).toEqual(now);
  for (const o of ops.filter(o => o.op === 'same')) expect(ref[o.ref]).toBe(now[o.new]);
  return ops;
};

describe('diffLines', () => {
  it('finds the lines that changed', () => {
    expect(show(['a', 'b', 'c', 'd'], ['a', 'x', 'c', 'd', 'e'])).toEqual([' a', '-b', '+x', ' c', ' d', '+e']);
    expect(show([], ['a'])).toEqual(['+a']);
    expect(show(['a'], [])).toEqual(['-a']);
    expect(show(['a', 'b'], ['a', 'b'])).toEqual([' a', ' b']);
  });

  it('is a shortest edit', () => {
    const ops = check('the quick brown fox jumps over the lazy dog'.split(' '), 'the quick red fox leaps over the very lazy dog'.split(' '));
    expect(ops.filter(o => o.op !== 'same')).toHaveLength(5);
  });

  it('holds on random texts', () => {
    let seed = 7;
    const random = n => (seed = (seed * 1103515245 + 12345) % 2147483648) % n;
    for (let round = 0; round < 50; round++) {
      const ref = Array.from({ length: random(40) }, () => `line ${random(8)}`);
      const now = ref.filter(() => random(5)).flatMap(line => random(4) ? [line] : [line, `new ${random(8)}`]);
      // never more edits than replacing everything
      expect(check(ref, now).length).toBeLessThanOrEqual(ref.length + now.length);
    }
  });

  it('gives up on texts too different to align, without losing lines', () => {
    const ref = Array.from({ length: 4000 }, (_, i) => `a${i}`), now = Array.from({ length: 4000 }, (_, i) => `b${i}`);
    const ops = check(['same', ...ref, 'end'], ['same', ...now, 'end']);
    expect(ops.filter(o => o.op === 'same')).toHaveLength(2);
  });

  it('is fast on big files with few changes', () => {
    const ref = Array.from({ length: 200_000 }, (_, i) => `line ${i}`);
    const now = ref.slice();
    for (let i = 1000; i < now.length; i += 5000) now[i] = 'changed';
    // the diff alone: check()'s expects over 200k lines take longer than the diff, and vary with the machine's load
    const started = performance.now();
    diffLines(ref, now);
    const elapsed = performance.now() - started;
    expect(check(ref, now).filter(o => o.op === 'added')).toHaveLength(40);
    // a quadratic diff takes minutes here
    expect(elapsed).toBeLessThan(2000);
  });
});

describe('folded', () => {
  it('keeps the changes and their context', () => {
    const ref = Array.from({ length: 30 }, (_, i) => `${i}`), now = ref.map(line => line === '15' ? 'x' : line);
    const blocks = folded(diffLines(ref, now), 2);
    expect(blocks.map(b => b.fold ?? b.rows.length)).toEqual([[0, 12], 6, [19, 30]]);
  });

  it('folds a text without changes whole', () => {
    expect(folded(diffLines(['a', 'b'], ['a', 'b']))).toEqual([{ fold: [0, 1] }]);
  });
});

it('pairs removed and added lines side by side', () => {
  const ops = diffLines(['a', 'b', 'c', 'd'], ['a', 'x', 'd']);
  expect(paired(ops).map(p => [p.left?.op, p.right?.op])).toEqual([['same', 'same'], ['removed', 'added'], ['removed', undefined], ['same', 'same']]);
});

it('finds where two lines differ', () => {
  expect(changedPart('loss: 0.25 ok', 'loss: 0.31 ok')).toEqual({ start: 8, end: 3 });
  expect(changedPart('aaa', 'aaaa')).toEqual({ start: 3, end: 0 });
});
