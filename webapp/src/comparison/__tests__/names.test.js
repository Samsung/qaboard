// What references are called when people didn't name them: a table of situations, then how names change (or don't) while
// people are on the page
import { DateTime } from 'luxon';
import { describe, expect, it } from 'vitest';
import { branches_asked, name_ends, name_references, reference_words } from '../names';
import { provenance } from '../provenance';

const now = DateTime.fromISO('2026-09-10T12:00:00Z', { zone: 'utc' });
const commit = (id, branch, date = '2026-09-02', batches = {}) => ({ id: id.repeat(40), branch, authored_datetime: `${date}T10:00:00`, message: 'A change', batches });
const new_commit = commit('a', 'feat/denoise', '2026-09-05');
const main = commit('b', 'main', '2026-09-08');
const old_main = commit('c', 'main', '2026-09-02');
const same_day = commit('d', 'main', '2026-09-02');
const denoiser = commit('e', 'feat/stronger-denoise', '2026-09-04');
const heads = { main: main.id, 'feat/stronger-denoise': denoiser.id, 'alice/denoise': 'f'.repeat(40), 'bob/denoise': '9'.repeat(40) };

const context = { new_commit, new_project: 'cv/isp', new_batch: 'default', new_filter: '', new_label: 'new', reference_branch: 'main', milestones_known: true, now };
// a reference as the page knows it. `of`: its commit
const ref = (of, side = {}) => {
  const all = { project: 'cv/isp', batch: 'default', filter: '', commit: of, commit_id: of?.id, ...side };
  return {
    latest: of && (of.branch in heads ? heads[of.branch] === of.id : null),
    ...all,
    id: [all.project, all.commit_id, all.batch, all.filter].join('/'),
  };
};
const named = (references, more, shown) => {
  const all = { ...context, ...more };
  return name_references(references.map(side => ({ ...side, origin: provenance({ ...side, milestone: side.milestone_name }, { ...all, commit: side.commit, latest: side.latest }) })), all, shown);
};
const names = (...args) => named(...args).names.map(one => one.pending ? '(loading)' : one.name);

describe('situations', () => {
  it.each([
    ['the latest commit of a branch: the branch', [ref(main)], ['main']],
    ['an older commit: the branch and the date, still true later', [ref(old_main)], ['main · Sep 2']],
    ['...of another year', [ref(commit('c', 'main', '2025-12-20'))], ['main · Dec 20 2025']],
    ['after a swap: the latest of a feature branch', [ref(denoiser)], ['feat/stronger-denoise']],
    ["we can't know if it's the latest: the date, true anyway", [ref(main, { latest: null })], ['main · Sep 8']],
    ['no branch: the id', [ref(commit('d', ''))], ['ddddddd']],
    ['runs outside git: whose they are', [ref({ id: '<local:alice>', branch: '', batches: {} })], ['alice 🏠']],
    ['a commit that could not load: its id', [ref(undefined, { commit_id: 'c'.repeat(40), error: '404' })], ['ccccccc']],
    ['...or what the link asked for, whole', [ref(undefined, { commit_id: 'release/2.x', error: '404' })], ['release/2.x']],
    ['a milestone', [ref(old_main, { milestone_name: 'v2.3' })], ['v2.3']],
    ["a milestone's runs, filtered: still the milestone", [ref(old_main, { filter: 'indoor', saved_as: 'v2.3' })], ['v2.3']],
    ['a filter is in the row, not in the name', [ref(main, { filter: 'indoor' })], ['main']],

    ['another batch of the same commit', [ref(new_commit, { batch: 'nightly' })], ['nightly']],
    ['the same commit, filtered', [ref(new_commit, { filter: 'indoor' })], ['filter indoor']],
    ['the new results themselves', [ref(new_commit)], ['same runs']],
    ["another commit's batch", [ref(main, { batch: 'nightly' })], ['nightly']],
    ["someone's local runs", [ref(main, { batch: '@bob| wide kernel' })], ['bob 🏠 wide kernel']],
    ["a batch the commit doesn't have: the page shows another one", [ref(commit('b', 'main', '2026-09-08', { default: {}, perf: {} }), { batch: 'nightly' })], ['main']],

    ['another project', [ref(main, { project: 'cv/isp-next' })], ['isp-next']],
    ['the same commit in another project', [ref(new_commit, { project: 'cv/isp-next' })], ['isp-next']],
    ['two projects with the same end', [ref(main, { project: 'cv/lab/isp' }), ref(main, { project: 'cv/prod/isp' })], ['cv/lab/isp', 'cv/prod/isp']],
    ['two references of another project', [ref(main, { project: 'cv/next' }), ref(old_main, { project: 'cv/next' })], ['next · main', 'next · main · Sep 2']],

    ['several commits of a branch', [ref(main), ref(old_main)], ['main', 'main · Sep 2']],
    ['...of the same day: the id instead of the date', [ref(old_main), ref(same_day)], ['main · ccccccc', 'main · ddddddd']],
    ["a tuning's batches", ['0.5', '1.5', '2'].map(n => ref(old_main, { batch: `denoise strength ${n}` })), ['denoise strength 0.5', 'denoise strength 1.5', 'denoise strength 2']],
    ['the same batch of two commits', [ref(main, { batch: 'nightly' }), ref(old_main, { batch: 'nightly' })], ['nightly · main', 'nightly · main · Sep 2']],
    ["...one of them new's commit: it says nothing more", [ref(new_commit, { batch: 'nightly' }), ref(main, { batch: 'nightly' })], ['nightly', 'nightly · main']],
    ['the same results, filtered or not', [ref(main), ref(main, { filter: 'indoor' })], ['main', 'main · indoor']],
    ['a milestone keeps its name, its filtered runs say their filter', [ref(old_main, { milestone_name: 'v2.3' }), ref(old_main, { filter: 'indoor', saved_as: 'v2.3' })], ['v2.3', 'v2.3 · indoor']],
    ['two milestones with the same name', [ref(old_main, { milestone_name: 'best' }), ref(denoiser, { milestone_name: 'best' })], ['best · main · Sep 2', 'best · feat/stronger-denoise']],
    ['copies', [ref(main), ref(main)], ['main', 'main (2)']],
    ['two branches with the same end', [ref(commit('f', 'alice/denoise')), ref(commit('9', 'bob/denoise'))], ['alice/denoise', 'bob/denoise']],
    ['a name people gave is theirs', [ref(old_main, { named: 'main' }), ref(main)], [undefined, 'main · bbbbbbb']],
  ])('%s', (_, references, expected) => {
    expect(names(references)).toEqual(expected);
  });

  it('says what differs from the new results: two nightlies are compared by their commits', () => {
    expect(names([ref(main, { batch: 'nightly' })], { new_batch: 'nightly' })).toEqual(['main']);
    expect(names([ref(main)], { new_batch: 'my tuning' })).toEqual(['main']);
    expect(names([ref(new_commit)], { new_batch: 'my tuning' })).toEqual(['default']);
    expect(names([ref(new_commit)], { new_filter: 'indoor' })).toEqual(['no filter']);
  });
  it('is never called like the new results', () => {
    expect(names([ref(main)], { new_label: 'main' })).toEqual(['main · bbbbbbb']);
    expect(names([ref(old_main, { filter: 'indoor', saved_as: 'v2.3' })], { new_label: 'v2.3' })).toEqual(['v2.3 · indoor']);
  });
});

describe('while people are on the page', () => {
  it('has no name until it is sure, rather than one that is replaced', () => {
    expect(names([ref(main)], { milestones_known: false })).toEqual(['(loading)']);
    expect(names([ref(undefined, { commit_id: main.id })])).toEqual(['(loading)']);
    expect(names([ref(main, { latest: undefined })])).toEqual(['(loading)']);
    // enough is known
    expect(names([ref(undefined, { commit_id: main.id, milestone_name: 'v2.3' })])).toEqual(['v2.3']);
    expect(names([ref(new_commit, { batch: 'nightly', latest: undefined })])).toEqual(['nightly']);
    // no reference, or none could be found
    expect(names([ref(undefined, { commit_id: '' })])).toEqual([undefined]);
    expect(names([ref(undefined, { commit_id: null, error: '404' })])).toEqual([undefined]);
  });
  it('knows from the link that a name will be ambiguous: it does not change when the other loads', () => {
    expect(names([ref(main, { batch: 'nightly' }), ref(undefined, { commit_id: old_main.id, batch: 'nightly' })])).toEqual(['nightly · main', '(loading)']);
  });
  it('stays the same when references are added, moved and removed, and gets longer only when it must', () => {
    const nightly = ref(main, { batch: 'nightly' }), other = ref(denoiser, { batch: 'nightly' }), perf = ref(main, { batch: 'perf' });
    let page = named([nightly]);
    expect(page.names[0].name).toBe('nightly');
    page = named([nightly, perf], {}, page.shown);
    expect(page.names.map(n => n.name)).toEqual(['nightly', 'perf']);
    page = named([nightly, perf, other], {}, page.shown);
    expect(page.names.map(n => n.name)).toEqual(['nightly · main', 'perf', 'nightly · feat/stronger-denoise']);
    // moved
    page = named([other, nightly, perf], {}, page.shown);
    expect(page.names.map(n => n.name)).toEqual(['nightly · feat/stronger-denoise', 'nightly · main', 'perf']);
    // the other one is gone: still true, it doesn't change again
    const before = page.shown;
    page = named([nightly, perf], {}, page.shown);
    expect(page.names.map(n => n.name)).toEqual(['nightly · main', 'perf']);
    // nothing new to remember: the page doesn't render again
    expect(page.shown).toBe(before);
    // the same link, opened later
    expect(names([nightly, perf])).toEqual(['nightly', 'perf']);
  });
  it('is as long as the others with the same name, also when it comes last', () => {
    const nightly = ref(main, { batch: 'nightly' }), other = ref(denoiser, { batch: 'nightly' });
    const { shown } = named([nightly, ref(undefined, { commit_id: denoiser.id, batch: 'nightly' })]);
    expect(names([nightly, other], {}, shown)).toEqual(['nightly · main', 'nightly · feat/stronger-denoise']);
  });
  it("remembers if it was the branch's latest: the page passes it back", () => {
    const { shown } = named([ref(main), ref(old_main)]);
    expect(shown[ref(main).id]).toEqual({ latest: true, says: [] });
    expect(shown[ref(old_main).id].latest).toBe(false);
  });
  it("asks later what it didn't need at first: new's own commit, before people picked another one", () => {
    const nightly = ref(denoiser, { batch: 'nightly', latest: undefined });
    const { shown } = named([nightly], { new_commit: denoiser });
    expect(shown[nightly.id]).toEqual({ latest: undefined, says: [] });
    expect(branches_asked([nightly], { project: 'cv/isp', reference_branch: 'main', milestones_known: true, shown })).toHaveLength(1);
    expect(named([{ ...nightly, latest: true }], {}, shown).shown[nightly.id].latest).toBe(true);
  });
  it('does not change when a refresh fails', () => {
    expect(names([ref(main, { error: '500' })])).toEqual(['main']);
  });
});

describe('branches_asked', () => {
  const ask = (references, more) => branches_asked(references, { project: 'cv/isp', reference_branch: 'main', milestones_known: true, ...more });
  it("asks the reference branch's at once, while the commit loads", () => {
    expect(ask([ref(undefined, { commit_id: 'b' })])).toEqual([{ project: 'cv/isp', branch: 'main' }]);
    // the default reference: we have it
    expect(ask([ref(undefined, { commit_id: null })])).toEqual([]);
  });
  it('asks each branch once', () => {
    expect(ask([ref(denoiser), ref(denoiser, { batch: 'x' }), ref(old_main)])).toEqual([{ project: 'cv/isp', branch: 'feat/stronger-denoise' }, { project: 'cv/isp', branch: 'main' }]);
  });
  it('asks nothing for what has a name, has no branch or is shown already', () => {
    expect(ask([ref(denoiser, { named: 'ours' }), ref(old_main, { milestone_name: 'v2.3' }), ref(new_commit, { is_new_commit: true }), ref(commit('d', ''))])).toEqual([]);
    expect(ask([ref(denoiser)], { shown: named([ref(denoiser)]).shown })).toEqual([]);
    expect(ask([ref(denoiser)], { milestones_known: false })).toEqual([]);
    // the row still says "Latest on main"
    expect(ask([ref(main, { named: 'ours' })])).toEqual([{ project: 'cv/isp', branch: 'main' }]);
  });
});

it.each([
  ['main', 'main', ''],
  ['main · Sep 2', 'main · Sep 2', ''],
  ['feat/stronger-denoise · Sep 2', 'feat/stronger-denoise', ' · Sep 2'],
  ['denoise strength 0.5', 'denoise strength', ' 0.5'],
  ['feature/low-light-denoise-v2', 'feature/low-light-denoise', '-v2'],
  ['feature/ABC_reworkedthewholepipeline', 'feature/ABC_reworkedthewholep', 'ipeline'],
])('long names are cut in the middle: %s', (name, start, end) => {
  expect(name_ends(name)).toEqual([start, end]);
});

it.each([
  ['nightly', 'nightly', ''],
  ['night/denoise-sweep-strength-0.75', 'night/denoise-sweep', '-strength-0.75'],
  ['tune-strength-0.5', 'tune', '-strength-0.5'],
  ['averyveryverylongword', 'averyv', 'eryverylongword'],
  ['averylongword', 'aver', 'ylongword'],
])('with more room, more of their end stays whole: %s', (name, start, end) => {
  expect(name_ends(name, 16)).toEqual([start, end]);
});

it('says what a reference is, whole, in its tooltip', () => {
  expect(reference_words(ref(main))).toEqual(['The latest commit with results on main when you opened the page: bbbbbbb, Sep 8, 2026']);
  expect(reference_words(ref(old_main, { batch: 'nightly', filter: 'indoor', project: 'cv/next' }), { page_project: 'cv/isp' }))
    .toEqual(['A commit on main, not its latest: ccccccc, Sep 2, 2026', 'Project: cv/next', 'Batch: nightly', 'Filter: indoor']);
});
