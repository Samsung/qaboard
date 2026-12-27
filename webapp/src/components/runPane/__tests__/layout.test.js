import { min_page_width, min_width, pane_layout } from '../layout';
import { rail_width } from '../../SidePanel';

const options = { shown: true, expanded: false, width: 300 };
const layout = props => pane_layout({ content_width: 1400, phone: false, options, wanted: null, ...props });

test('next to the page: half of the room by default, or what people chose', () => {
  expect(layout()).toMatchObject({ right: rail_width, width: (1400 - rail_width) / 2, space: (1400 - rail_width) / 2, overlay: false });
  expect(layout({ wanted: 500 }).width).toBe(500);
  // the page keeps some room, and so does the pane
  expect(layout({ wanted: 5000 }).width).toBe(1400 - rail_width - min_page_width);
  expect(layout({ wanted: 10 }).width).toBe(min_width);
});

test('the view options stay open next to it when they fit', () => {
  const expanded = { ...options, expanded: true };
  expect(layout({ options: expanded })).toMatchObject({ options_fit: true, right: 300 });
  expect(layout({ options: expanded, content_width: 1100 })).toMatchObject({ options_fit: false, right: rail_width, overlay: false });
  // without view options there is no rail
  expect(layout({ options: { ...expanded, shown: false } }).right).toBe(0);
});

test('covers the page when it is too narrow for both, all of it on phones', () => {
  const narrow = layout({ content_width: 800 });
  expect(narrow).toMatchObject({ overlay: true, space: 0 });
  expect(narrow.width).toBeLessThan(800 - rail_width);
  expect(layout({ content_width: 390, phone: true })).toMatchObject({ phone: true, overlay: true, width: 390, right: 0, space: 0 });
});
