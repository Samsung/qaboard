// Which layout Visualizations shows: the URL's, else the browser's preference, among those that make sense
import { layout_in_url, offered_layouts, resolve_layout, setRunsLayout, sheet_height } from '../layout';
import { usePrefsStore, with_saved } from '../../stores/prefs';

afterEach(() => window.history.replaceState(null, '', '/'));

test('a contact sheet is offered with images only, and By parameters has its own cards', () => {
  expect(offered_layouts({ has_images: true })).toEqual(['cards', 'sheet', 'tiles', 'rows']);
  expect(offered_layouts({ has_images: false })).toEqual(['cards', 'tiles', 'rows']);
  expect(offered_layouts({ has_images: true, by_parameters: true })).toEqual([]);
});

test('layouts that make no sense here, or that nobody knows, show the cards', () => {
  expect(resolve_layout('tiles', { has_images: false })).toBe('tiles');
  expect(resolve_layout('sheet', { has_images: false })).toBe('cards');
  expect(resolve_layout('mosaic', { has_images: true })).toBe('cards');
  // By parameters still shows its images as a contact sheet
  expect(resolve_layout('sheet', { has_images: true, by_parameters: true })).toBe('sheet');
  expect(resolve_layout('rows', { has_images: true, by_parameters: true })).toBe('cards');
});

test('choosing a layout changes the preference, and takes the one of a link out of the URL', () => {
  window.history.replaceState(null, '', '/p/commit/a?layout=rows&reference=b');
  setRunsLayout('tiles');
  expect(usePrefsStore.getState().runsLayout).toBe('tiles');
  expect(window.location.search).toBe('?reference=b');
});

test("links have a layout when it isn't people's own", () => {
  usePrefsStore.getState().setRunsLayout('rows');
  expect(layout_in_url('rows')).toBeUndefined();
  expect(layout_in_url('cards')).toBe('cards');
});

test('people who had chosen the contact sheet keep it, as a layout', () => {
  const defaults = { runsLayout: 'cards', favorites: {} };
  expect(with_saved({ imageContactSheet: true, favorites: { p: true } }, defaults)).toEqual({ runsLayout: 'sheet', favorites: { p: true } });
  expect(with_saved({ imageContactSheet: false }, defaults)).toEqual(defaults);
  // what they chose since wins
  expect(with_saved({ imageContactSheet: true, runsLayout: 'tiles' }, defaults).runsLayout).toBe('tiles');
  expect(with_saved(undefined, defaults)).toEqual(defaults);
});

test("the sheet's strips follow the window's height, within reason", () => {
  expect([400, 1000, 2000].map(sheet_height)).toEqual([180, 300, 360]);
});
