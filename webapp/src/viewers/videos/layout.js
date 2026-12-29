// Where the panes of the video viewer go: as large as the room allows, keeping the videos' aspect ratio.
// In a row: side by side (2), or the videos on each side of their difference (3). In full screen they can stack: the
// difference under the videos where it makes them larger, like the image viewer does, or the two videos one above the
// other, only where they get much larger (STACK_GAIN).
// Zoomed in, in full screen, the panes also grow with the videos, until they fill the room: no empty bands around them.

// People who pick "Side by side" expect it: a screen a bit less wide than usual (16:10, 3:2) isn't a reason to stack
// 16:9 videos, a portrait screen or panoramas are.
const STACK_GAIN = 1.5;

// count: 1, 2 or 3 panes; width, height: the room; aspect: width / height of the videos; stack: may stack them;
// grow: the zoom the panes grow with, null to keep them at the videos' size.
// Returns the panes' size now (`pane`) and at most (`max_pane`). The videos fit in `fit`, whatever the zoom: see fitRect.
// `margin` is what a pane can still grow by, on each side.
export const layoutPanes = ({ count, width, height, aspect, gap, stack = false, grow = null }) => {
  const fit = (columns, rows) => Math.floor(Math.max(0, Math.min(
    (width - (columns - 1) * gap) / columns,
    (height - (rows - 1) * gap) / rows * aspect,
  )));
  const stacked_columns = count === 3 ? 2 : 1;
  const stacked = stack && count > 1 && fit(stacked_columns, 2) > fit(count, 1) * (count === 2 ? STACK_GAIN : 1);
  const columns = stacked ? stacked_columns : count;
  const rows = stacked ? 2 : 1;
  const pane_width = fit(columns, rows);
  const fitted = { width: pane_width, height: Math.floor(pane_width / aspect) };
  const max_pane = grow === null ? { ...fitted, fit: fitted } : {
    width: Math.max(fitted.width, Math.floor((width - (columns - 1) * gap) / columns)),
    height: Math.max(fitted.height, Math.floor((height - (rows - 1) * gap) / rows)),
    fit: fitted,
  };
  const zoom = Math.max(1, grow ?? 1);
  const pane = {
    width: Math.min(max_pane.width, Math.floor(fitted.width * zoom)),
    height: Math.min(max_pane.height, Math.floor(fitted.height * zoom)),
    fit: fitted,
  };
  const step_x = pane.width + gap;
  const step_y = pane.height + gap;
  const origins = !stacked ? Array.from({ length: count }, (_, i) => ({ left: i * step_x, top: 0 }))
    : count === 2 ? [{ left: 0, top: 0 }, { left: 0, top: step_y }]
    // the videos on top, their difference (the middle pane) under them
    : [{ left: 0, top: 0 }, { left: Math.round(step_x / 2), top: step_y }, { left: step_x, top: 0 }];
  return {
    pane,
    max_pane,
    margin: { x: (max_pane.width - pane.width) / 2, y: (max_pane.height - pane.height) / 2 },
    stacked,
    origins,
    width: columns * pane.width + (columns - 1) * gap,
    height: rows * pane.height + (rows - 1) * gap,
  };
};

// The pane at (x, y) of the stage, or the closest, and where in it
export const paneAt = ({ origins, pane }, x, y) => {
  const distance = ({ left, top }) => Math.hypot(
    Math.max(0, left - x, x - (left + pane.width)),
    Math.max(0, top - y, y - (top + pane.height)),
  );
  let index = 0;
  origins.forEach((origin, i) => {
    if (distance(origin) < distance(origins[index])) index = i;
  });
  return { x: x - origins[index].left, y: y - origins[index].top, pane: index };
};
