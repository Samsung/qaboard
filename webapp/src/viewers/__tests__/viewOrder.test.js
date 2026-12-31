// The order people give the visualizations of the runs' cards
import { move_view, order_views } from '../viewOrder';

const views = names => names.map(name => ({ name, path: `${name}.png` }));
const ordered = (names, saved) => order_views(views(names), saved).map(view => view.name);

describe('order_views', () => {
  test('the same array when nobody chose', () => {
    const all = views(['a', 'b']);
    expect(order_views(all, undefined)).toBe(all);
    expect(order_views(all, [])).toBe(all);
    // saved by another version
    expect(order_views(all, { a: 1 })).toBe(all);
  });

  test("what the saved order doesn't name goes after what it follows by default", () => {
    expect(ordered(['a', 'b', 'c'], ['c', 'a', 'b'])).toEqual(['c', 'a', 'b']);
    expect(ordered(['a', 'new', 'b', 'c'], ['c', 'a', 'b'])).toEqual(['c', 'a', 'new', 'b']);
    expect(ordered(['new', 'newer', 'a', 'b'], ['b', 'a'])).toEqual(['new', 'newer', 'b', 'a']);
  });

  test("what isn't there is ignored", () => {
    expect(ordered(['a', 'b'], ['gone', 'b', 'other', 'a'])).toEqual(['b', 'a']);
  });

  test('without names, or with the same one twice', () => {
    const unnamed = [{ path: 'a.png' }, { path: 'b.png' }];
    expect(order_views(unnamed, ['b.png', 'a.png'])).toEqual(unnamed.toReversed());
    const twice = [{ name: 'a', path: '1.png' }, { name: 'b', path: 'b.png' }, { name: 'a', path: '2.png' }];
    expect(order_views(twice, ['b', 'a']).map(view => view.path)).toEqual(['b.png', '1.png', '2.png']);
  });
});

describe('move_view', () => {
  const all = views(['a', 'b', 'c', 'd']);

  test('takes the place of the target, up or down', () => {
    expect(move_view(all, undefined, 'd', 'b')).toEqual(['a', 'd', 'b', 'c']);
    expect(move_view(all, undefined, 'a', 'c')).toEqual(['b', 'c', 'a', 'd']);
    expect(move_view(all, ['a', 'd', 'b', 'c'], 'c', 'a')).toEqual(['c', 'a', 'd', 'b']);
  });

  test('back where it was, there is nothing to save', () => {
    expect(move_view(all, ['b', 'a', 'c', 'd'], 'a', 'b')).toBeUndefined();
  });

  test("keeps the place of what isn't there, for the pages that have it", () => {
    expect(move_view(views(['a', 'b']), ['series', 'b', 'a'], 'a', 'b')).toEqual(['series', 'a', 'b']);
  });
});
