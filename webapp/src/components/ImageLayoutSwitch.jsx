// How the cards' images show: the regular viewer with its toolbar, or a contact sheet (each run's images in one row,
// to scan down the page). Above the cards, where people see there are two: it's also in the View options, and the
// images of a contact sheet have a button back. Remembered in the browser.
import { SegmentedControl, Tooltip } from "@blueprintjs/core";

import { usePrefsStore } from "../stores/prefs";
import { card_in_view, keep_in_view } from "./CardWidthButton";

const options = [
  { value: 'regular', label: 'Regular view' },
  { value: 'contact-sheet', label: 'Contact sheet' },
];

// `top`: where the page's content starts, below its fixed headers (in pixels)
const ImageLayoutSwitch = ({ top = 0 }) => {
  const contact_sheet = usePrefsStore(state => state.imageContactSheet);
  const setContactSheet = usePrefsStore(state => state.setImageContactSheet);
  const change = value => {
    // the cards get shorter or taller: people stay on the run they were looking at
    const anchor = card_in_view(top);
    setContactSheet(value === 'contact-sheet');
    keep_in_view(anchor);
  };
  return <Tooltip
    content={<span style={{ display: 'block', maxWidth: 300 }}>
      Regular view: the images with their toolbar. Contact sheet: each run's images in one row, to compare many runs down the page.
    </span>}
    placement="bottom"
  >
    <SegmentedControl
      aria-label="How images show"
      size="small"
      options={options}
      value={contact_sheet ? 'contact-sheet' : 'regular'}
      onValueChange={change}
    />
  </Tooltip>;
};

export { ImageLayoutSwitch };
