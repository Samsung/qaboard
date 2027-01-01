// How the runs show, above them: cards, a contact sheet, tiles or rows (layout.js). People stay at the run they were
// looking at when they change it.
import { SegmentedControl, Tooltip } from "@blueprintjs/core";

import { run_element, useCurrentRunStore } from "../routing/currentRun";
import { setRunsLayout } from "./layout";

const about = {
  cards: ['Cards', "each run's viewers, one after the other"],
  sheet: ['Sheet', "a strip per run: its metrics next to its images, to compare images down the page"],
  tiles: ['Tiles', 'a small image per run with its main metrics, to find those worth a look'],
  rows: ['Rows', 'a line per run, with what changed and its metrics'],
};
const options = layouts => layouts.map(layout => ({ value: layout, label: about[layout][0] }));

// Their elements, but not the run pane's card
const element_of = id => [...document.querySelectorAll(`[data-output-id="${CSS.escape(id)}"]`)].find(element => !element.closest('#run-pane'));

// The run people look at: the one kept in place by the last change, the one open, else the first below the page's
// headers (`top`, in px). null at the start of the list: the page stays where it is
let kept = null;
const place = top => {
  // they went from one layout to another without scrolling: still the same run, wherever its line starts
  const same = kept && Math.abs(kept.scroll - window.scrollY) < 2 && element_of(kept.id);
  if (same) return { id: kept.id, top: same.getBoundingClientRect().top };
  const current = run_element(useCurrentRunStore.getState().run);
  if (current) return { id: current.dataset.outputId, top: current.getBoundingClientRect().top };
  const elements = [...document.querySelectorAll('[data-output-id]')].filter(element => !element.closest('#run-pane'));
  if (!elements.length || elements[0].getBoundingClientRect().top >= top) return null;
  const first = elements.find(element => element.getBoundingClientRect().bottom > top + covered);
  return first ? { id: first.dataset.outputId, top: first.getBoundingClientRect().top } : null;
};
// the header of the run's section, and the names of the rows' metrics
const covered = 72;
const give_back = (at, top) => {
  const element = element_of(at.id);
  if (!element) return;
  // under the headers, where it was if it was in view
  const wanted = Math.min(Math.max(at.top, top + covered), window.innerHeight / 2);
  const moved = element.getBoundingClientRect().top - wanted;
  if (Math.abs(moved) > 1) window.scrollBy({ top: moved, behavior: 'instant' });
  kept = { id: at.id, scroll: window.scrollY };
};

// top: where the page's content starts, below its fixed headers (in px)
export const changeRunsLayout = (value, top = 0) => {
  const at = place(top);
  setRunsLayout(value);
  if (!at) return;
  // after React's render, then once more after what's above it has its size
  requestAnimationFrame(() => requestAnimationFrame(() => give_back(at, top)));
  setTimeout(() => give_back(at, top), 300);
};

// layouts: those offered
export const LayoutSwitch = ({ layouts, layout, top = 0 }) => {
  if (layouts.length < 2) return null;
  return <Tooltip
    content={<span style={{ display: 'block', maxWidth: 320 }}>
      {layouts.map(name => <span key={name} style={{ display: 'block' }}><strong>{about[name][0]}</strong>: {about[name][1]}</span>)}
    </span>}
    placement="bottom"
    hoverOpenDelay={400}
  >
    <SegmentedControl
      aria-label="How the runs show"
      size="small"
      options={options(layouts)}
      value={layout}
      onValueChange={value => changeRunsLayout(value, top)}
    />
  </Tooltip>;
};
