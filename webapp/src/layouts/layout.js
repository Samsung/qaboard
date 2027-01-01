// How a commit's runs show in Visualizations: which layout, where it's kept, and where it applies.
// - cards: each run's viewers, one run after the other. sheet: a strip per run, its metrics
//   next to its images, small and in one row (contact sheet): to compare images down the page
// - tiles: a cover image per run, to find some. rows: a line per run, for many runs or without images. Both open their
//   runs in the run pane (components/runPane/)
// The URL says (?layout=), else the browser's preference. Choosing one changes the preference: the URL has a layout only
// when it isn't people's own, e.g. a link they were sent.
// Design: docs/design/exploring-runs.md
import { createContext, useContext } from "react";

import { parse_query, updateSelected } from "../routing/selection";
import { run_layouts, usePrefsStore } from "../stores/prefs";

export const is_dense = layout => layout === 'tiles' || layout === 'rows';

// The layouts the runs can have. A contact sheet needs images; By parameters has its own cards, one per test
export const offered_layouts = ({ has_images, by_parameters = false }) => by_parameters ? [] : run_layouts.filter(layout => layout !== 'sheet' || has_images);

// The layout shown, from the one wanted. By parameters shows cards, with their images as a contact sheet if wanted.
export const resolve_layout = (wanted, { has_images, by_parameters = false }) => {
  const possible = by_parameters ? ['cards', ...(has_images ? ['sheet'] : [])] : offered_layouts({ has_images });
  return possible.includes(wanted) ? wanted : 'cards';
};

// `in_url`: ?layout=
export const useLayoutWanted = in_url => {
  const preferred = usePrefsStore(state => state.runsLayout);
  return run_layouts.includes(in_url) ? in_url : preferred;
};

export const setRunsLayout = layout => {
  usePrefsStore.getState().setRunsLayout(layout);
  if (parse_query(window.location.search).layout !== undefined) updateSelected({ layout: undefined }, { replace: true });
};
// ?layout= of a link to `layout`: nothing when it's people's own
export const layout_in_url = layout => layout === usePrefsStore.getState().runsLayout ? undefined : layout;

// How high the sheet's images are, at most, in px: a few runs show at once, and people zoom in all of them together.
// loadingRoom.jsx keeps the same room, in CSS
export const sheet_height = window_height => Math.min(360, Math.max(180, Math.round(0.3 * window_height)));
export const sheet_height_css = 'clamp(180px, 30vh, 360px)';

// The layout the commit page shows. null elsewhere (Trends' previews...), where images follow the preference
export const RunsLayoutContext = createContext(null);
export const useContactSheet = () => {
  const shown = useContext(RunsLayoutContext);
  const preferred = usePrefsStore(state => state.runsLayout);
  return (shown ?? preferred) === 'sheet';
};
// Inside a strip of the sheet (viewers/OutputCard.jsx), where images are small. Not in the run pane, Output files, Trends'
// previews..., that show one run or have no strips
export const InStripContext = createContext(false);
