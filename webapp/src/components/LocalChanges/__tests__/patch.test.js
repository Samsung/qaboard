import { describe, expect, it } from 'vitest';

import { diffLines, folded } from '../../../utils/lineDiff';
import { by_relevance, compare_patches, edited_part, excerpt, file_blocks, file_kind, parse_patch } from '../patch';

// What `git diff` writes for a file: `ids` are those of its contents
const patch_of = (path, before, after, ids = ['1111111', '2222222']) => {
  const hunks = [];
  let old = 1, now = 1;
  for (const block of folded(diffLines(before, after))) {
    if (block.fold) {
      old += block.fold[1] - block.fold[0] + 1;
      now += block.fold[1] - block.fold[0] + 1;
      continue;
    }
    const nb_old = block.rows.filter(r => r.op !== 'added').length, nb_new = block.rows.filter(r => r.op !== 'removed').length;
    hunks.push(`@@ -${nb_old ? old : old - 1},${nb_old} +${nb_new ? now : now - 1},${nb_new} @@`,
      ...block.rows.map(r => r.op === 'same' ? ` ${before[r.ref]}` : r.op === 'removed' ? `-${before[r.ref]}` : `+${after[r.new]}`));
    old += nb_old;
    now += nb_new;
  }
  return [`diff --git a/${path} b/${path}`, ...(before.length === 0 ? ['new file mode 100644'] : []), `index ${ids[0]}..${ids[1]} 100644`, `--- a/${path}`, `+++ b/${path}`, ...hunks, ''].join('\n');
};
const texts = blocks => blocks.flat().filter(r => r.op !== 'same').map(r => `${r.op === 'added' ? '+' : '-'}${r.text}`);
const file = (path, more) => ({ path, status: 'M', added: 1, deleted: 1, ...more });


describe('parse_patch', () => {
  it('reads the files, their changes and their line numbers', () => {
    const files = parse_patch([
      'diff --git a/src/my file.py b/src/my file.py', 'index 1a2b3c4..5d6e7f8 100644', '--- a/src/my file.py', '+++ b/src/my file.py',
      '@@ -10,3 +10,4 @@ def f():', ' a', '-b', '+B', '+C', ' d',
      'diff --git a/new.py b/new.py', 'new file mode 100644', 'index 0000000..1234567', '--- /dev/null', '+++ b/new.py', '@@ -0,0 +1 @@', '+x = 1', '\\ No newline at end of file',
      'diff --git a/old.py b/old.py', 'deleted file mode 100644', 'index 1234567..0000000', '--- a/old.py', '+++ /dev/null', '@@ -1 +0,0 @@', '-x = 1',
      'diff --git a/a.png b/a.png', 'index 1234567..89abcde 100644', 'Binary files a/a.png and b/a.png differ', '',
    ].join('\n'));
    expect(files.map(f => [f.path, f.status, f.added, f.deleted, f.binary])).toEqual([
      ['src/my file.py', 'M', 2, 1, false], ['new.py', 'A', 1, 0, false], ['old.py', 'D', 0, 1, false], ['a.png', 'M', 0, 0, true],
    ]);
    expect(files[0]).toMatchObject({ old: '1a2b3c4', new: '5d6e7f8' });
    expect(file_blocks(files[0])).toEqual([[
      { op: 'same', text: 'a', old: 10, new: 10 }, { op: 'removed', text: 'b', old: 11, new: null },
      { op: 'added', text: 'B', old: null, new: 11 }, { op: 'added', text: 'C', old: null, new: 12 }, { op: 'same', text: 'd', old: 12, new: 13 },
    ]]);
    expect(file_blocks(files[1])[0][0]).toMatchObject({ text: 'x = 1 ⊘ no newline at the end of the file', new: 1 });
  });

  it("isn't fooled by changed lines that look like headers", () => {
    const [sql, ...others] = parse_patch(['diff --git a/q.sql b/q.sql', 'index 1..2', '--- a/q.sql', '+++ b/q.sql', '@@ -1,2 +1,2 @@', '--- a/old comment', '+++ b/new comment', ' diff --git a/x b/x', ''].join('\n'));
    expect(others).toEqual([]);
    expect(texts(file_blocks(sql))).toEqual(['--- a/old comment', '+++ b/new comment']);
  });

  it("reads git's quoted paths", () => {
    expect(parse_patch('diff --git "a/caf\\303\\251 \\"1\\".py" "b/caf\\303\\251 \\"1\\".py"\n')[0].path).toBe('café "1".py');
  });

  it.each([[''], [undefined], ['not a patch\n+++ b/x\n@@ -1 +1 @@\n+a']])('finds nothing in %j', text => {
    expect(parse_patch(text)).toEqual([]);
  });
});


describe('relevance', () => {
  it('puts what explains a result first', () => {
    const files = [
      file('uv.lock', { added: 900 }), file('README.md'), file('assets/a.png', { binary: true }), file('tests/test_model.py'), file('scratch.py', { status: '?', added: 80 }),
      file('notes.ipynb', { added: 400 }), file('train.py'), file('src/model.py', { added: 30 }), file('data/labels.csv', { added: 5000 }), file('configs/base.yaml'),
    ];
    expect(by_relevance(files, { script: 'train.py' }).map(f => f.path)).toEqual([
      'train.py', 'src/model.py', 'configs/base.yaml', 'scratch.py', 'tests/test_model.py', 'notes.ipynb', 'README.md', 'data/labels.csv', 'uv.lock', 'assets/a.png',
    ]);
  });

  it.each([
    ['src/lock.py', null], ['package-lock.json', 'lock file'], ['poetry.lock', 'lock file'], ['api_pb2.py', 'generated'], ['requirements.txt', null], ['CMakeLists.txt', null],
    ['latest/run.py', null], ['src/contest.cpp', null], ['src/a_test.go', 'test'], ['log.txt', 'data'],
  ])('%s: %s', (path, name) => {
    expect(file_kind({ hunks: [], added: 1, deleted: 1, path }).name).toBe(name);
  });

  it('puts reformatted files, and large generated configurations, aside', () => {
    const [reformatted] = parse_patch(patch_of('a.py', ['if x:', '  y'], ['if x:', '    y']));
    expect(file_kind(reformatted).name).toBe('only spaces');
    expect(file_kind({ path: 'dump.json', hunks: [], added: 3000, deleted: 0 }).name).toBe('data');
  });
});


describe('excerpt', () => {
  const lines = n => Array.from({ length: n }, (_, i) => `line ${i}`);
  it('shows a few lines of the files that matter, and names the others', () => {
    const long = parse_patch(patch_of('new.py', [], lines(100)));
    const small = parse_patch(patch_of('train.py', lines(20), lines(20).with(10, 'changed')));
    const lock = parse_patch(patch_of('uv.lock', lines(3), lines(2)));
    const { shown, others } = excerpt(by_relevance([...long, ...small, ...lock]), { per_file: 12, lines: 24 });
    expect(shown.map(f => [f.path, f.blocks.flat().length, f.hidden])).toEqual([['train.py', 4, 0], ['new.py', 12, 88]]);
    expect(texts(shown[0].blocks)).toEqual(['-line 10', '+changed']);
    expect(others.map(f => f.path)).toEqual(['uv.lock']);
  });
});


describe('compare_patches', () => {
  const base = ['lr = 0.1', 'a', 'b', 'c', 'd', 'e', 'f', 'g', 'h', 'epochs = 10', 'z'];
  const parsed = (after, id) => parse_patch(patch_of('train.py', base, after, ['ba5e000', id]));

  it('shows what changed between two experiments, not what both changed', () => {
    const a = parsed(base.with(0, 'lr = 0.01').with(9, 'epochs = 20'), 'aaaaaaa');
    const b = parsed(base.with(0, 'lr = 0.001').with(9, 'epochs = 20'), 'bbbbbbb');
    const { files, same } = compare_patches(a, b, { same_commit: true });
    expect(same).toEqual([]);
    expect(files).toHaveLength(1);
    expect(files[0]).toMatchObject({ path: 'train.py', change: 'both', separate: false, added: 1, deleted: 1 });
    expect(texts(files[0].blocks)).toEqual(['-lr = 0.01', '+lr = 0.001']);
  });

  it('shows a change that was undone', () => {
    const { files } = compare_patches(parsed(base.with(0, 'lr = 0.01'), 'aaaaaaa'), [], { same_commit: true });
    expect(files[0].change).toBe('only_a');
    expect(texts(files[0].blocks)).toEqual(['-lr = 0.01', '+lr = 0.1']);
  });

  it('knows files changed in the same way, whatever they started from', () => {
    const b = parse_patch(patch_of('train.py', ['other'], base, ['07e4000', 'aaaaaaa01']));
    expect(compare_patches(parsed(base.with(0, 'x'), 'aaaaaaa'), b)).toEqual({ files: [], same: ['train.py'] });
  });

  it("doesn't compare line by line files that start from other versions", () => {
    const b = parse_patch(patch_of('train.py', ['lr = 1'], ['lr = 2'], ['07e4000', 'ccccccc']));
    const [compared] = compare_patches(parsed(base.with(0, 'lr = 0.01'), 'aaaaaaa'), b).files;
    expect(compared).toMatchObject({ separate: true, blocks: [] });
    expect(texts(compared.blocks_a)).toEqual(['-lr = 0.1', '+lr = 0.01']);
    expect(texts(compared.blocks_b)).toEqual(['-lr = 1', '+lr = 2']);
    // the other run's version of the file isn't known either
    expect(compare_patches(parsed(base.with(0, 'x'), 'aaaaaaa'), []).files[0]).toMatchObject({ change: 'only_a', separate: true });
  });

  it('is exact: applied to the first version, the difference gives the second', () => {
    // the same numbers each time (mulberry32)
    let seed = 7;
    const random = n => {
      seed = (seed + 0x6D2B79F5) | 0;
      let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return Math.floor(((t ^ (t >>> 14)) >>> 0) / 4294967296 * n);
    };
    const edit = lines => {
      const edited = [...lines];
      for (let k = random(5); k >= 0; k--) {
        const at = random(edited.length + 1);
        const what = random(3);
        if (what === 0) edited.splice(at, 0, `new ${random(9)}`);
        else if (what === 1) edited.splice(at, 1 + random(3));
        else if (at < edited.length) edited[at] = `edited ${random(9)}`;
      }
      return edited;
    };
    let compared = 0;
    for (let n = 0; n < 400; n++) {
      const start = Array.from({ length: random(60) }, () => `line ${random(12)}`);
      const [before, after] = [edit(start), edit(start)];
      const [a, b] = [before, after].map((version, i) => parse_patch(patch_of('f', start, version, ['ba5e', `${i}${i}${i}${i}`])));
      const rows = compare_patches(a, b, { same_commit: true }).files.flatMap(f => f.blocks.flat());
      // the lines it says are there, at the numbers it says
      expect(rows.filter(r => r.old !== null).map(r => before[r.old - 1])).toEqual(rows.filter(r => r.old !== null).map(r => r.text));
      expect(rows.filter(r => r.new !== null).map(r => after[r.new - 1])).toEqual(rows.filter(r => r.new !== null).map(r => r.text));
      // and what it doesn't show is the same in both
      const old = new Set(rows.map(r => r.old)), now = new Set(rows.map(r => r.new));
      expect(before.filter((_, i) => !old.has(i + 1))).toEqual(after.filter((_, i) => !now.has(i + 1)));
      compared += rows.length;
    }
    expect(compared).toBeGreaterThan(1000);
  });
});


describe('edited_part', () => {
  const marked = (text, other) => {
    const { start, end } = edited_part(text, other);
    return `${text.slice(0, start)}[${text.slice(start, text.length - end)}]${text.slice(text.length - end)}`;
  };
  it.each([
    ['ALPHA = 0.25', 'ALPHA = 0.5', 'ALPHA = [0.25]', 'ALPHA = [0.5]'],
    ['f(a, b)', 'f(a, c, b)', 'f(a, []b)', 'f(a, [c, ]b)'],
    ['x = old_name(1)', 'x = new_name(1)', 'x = [old_name](1)', 'x = [new_name](1)'],
    ['same', 'same', 'same[]', 'same[]'],
  ])('marks whole words: %s → %s', (a, b, marked_a, marked_b) => {
    expect([marked(a, b), marked(b, a)]).toEqual([marked_a, marked_b]);
  });
});
