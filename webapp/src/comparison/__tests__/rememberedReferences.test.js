import { offer, to_remember } from '../rememberedReferences';
import { selection_from_url } from '../../routing/selection';
import { route_paths } from '../../routing/route_paths';

// a page, with what it finds out: the latest commit on the reference branch
const page = (commit, search = '') => {
  const selected = selection_from_url({ path: route_paths.commit, params: { project_id: 'p', name: commit } }, search);
  return {
    project: 'p', selected, new_commit: { id: commit },
    references: selected.references.map(side => ({ ...side, commit_id: side.commit_id ?? 'main1', display_label: side.label || side.commit_id || 'main' })),
  };
};
const four = '?compare[0][commit]=a&compare[0][batch]=weak&compare[1][commit]=a&compare[1][batch]=strong&compare[2]=rel&base=new';
const last = to_remember(page('a', four));

test('remembers several references only: with one, there is nothing to set up again', () => {
  expect(to_remember(page('a'))).toBeNull();
  expect(to_remember(page('a', '?reference=rel'))).toBeNull();
  expect(last).toMatchObject({ project: 'p', commit: 'a', ref_index: 0, base: 'new' });
  // the one that follows the reference branch still does
  expect(last.references.map(side => side.commit_id)).toEqual([null, 'a', 'a', 'rel']);
});

test('another commit is offered them all, as they were', () => {
  const { names, changes } = offer(last, page('b'));
  expect(names).toEqual(['main', 'a', 'a', 'rel']);
  expect(changes).toMatchObject({ base: 'new', ref_commit_id: undefined, ref_index: 0 });
  expect(changes.other_refs.map(side => [side.commit_id, side.batch])).toEqual([['a', 'weak'], ['a', 'strong'], ['rel', 'default']]);
});

test("the page's own results aren't one of their references", () => {
  expect(offer(last, page('a', '?batch=weak')).changes.other_refs.map(side => side.batch)).toEqual(['strong', 'default']);
  // that was the only other one
  const two = to_remember(page('b', '?compare=a'));
  expect(offer(two, page('a'))).toBeNull();
});

test('the reference compared stays the one compared; when it is the page itself, the first is', () => {
  const second = to_remember(page('b', '?reference=rel&compare=x&compare=y&ref_index=1'));
  expect(second.references.map(side => side.commit_id)).toEqual(['x', 'rel', 'y']);
  expect(offer(second, page('c')).changes).toMatchObject({ ref_commit_id: 'rel', ref_index: 1 });
  expect(offer(second, page('rel')).changes).toMatchObject({ ref_commit_id: 'x', ref_index: 0 });
});

test('nothing when people already chose, or in another project', () => {
  expect(offer(null, page('b'))).toBeNull();
  expect(offer(last, page('b', '?compare=z'))).toBeNull();
  // a link to a comparison with something else
  expect(offer(last, page('b', '?reference=other'))).toBeNull();
  // one of those they had: the others are missing
  expect(offer(last, page('b', '?reference=rel'))).not.toBeNull();
  expect(offer({ ...last, project: 'q' }, page('b'))).toBeNull();
});

test('the default reference is the latest when people come back, not the commit it was', () => {
  // the page writes the id of the one it found
  const on_main = (page, id) => ({ ...page, references: page.references.map((side, i) => i === 0 ? { ...side, is_default: true, commit_id: id, origin: { kind: 'latest' } } : side) });
  const before = to_remember(on_main(page('b', '?reference=main1&compare=rel'), 'main1'));
  expect(before.references.map(side => side.commit_id)).toEqual([null, 'rel']);
  // someone pushed since: offered before the page has written the new id, and after
  for (const search of ['', '?reference=main2']) {
    const { names, changes } = offer(before, on_main(page('c', search), 'main2'));
    expect(names).toHaveLength(2);
    expect(changes).toMatchObject({ ref_commit_id: 'main2', ref_index: 0 });
  }
  // the page of that latest commit: it isn't compared with itself
  expect(offer(before, on_main(page('main2', '?reference=main2'), 'main2')).changes).toMatchObject({ ref_commit_id: 'rel', other_refs: [] });
  // people gave it a name: they meant that commit
  expect(to_remember(on_main(page('b', '?reference=main1&label_ref=v1&compare=rel'), 'main1')).references[0].commit_id).toBe('main1');
});
