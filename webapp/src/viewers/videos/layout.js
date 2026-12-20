// Where the panes of the video viewer go: as large as the room allows, keeping the videos' aspect ratio.
// In a row: side by side (2), or the videos on each side of their difference (3). Where it makes them larger, e.g. in
// full screen, they can stack: the two videos one above the other, or the difference under the videos, like the image
// viewer does.

// count: 1, 2 or 3 panes; width, height: the room; aspect: width / height of the videos; stack: may stack them
export const layoutPanes = ({ count, width, height, aspect, gap, stack = false }) => {
  const fit = (columns, rows) => Math.floor(Math.max(0, Math.min(
    (width - (columns - 1) * gap) / columns,
    (height - (rows - 1) * gap) / rows * aspect,
  )));
  const stacked_columns = count === 3 ? 2 : 1;
  const stacked = stack && count > 1 && fit(stacked_columns, 2) > fit(count, 1);
  const columns = stacked ? stacked_columns : count;
  const rows = stacked ? 2 : 1;
  const pane_width = fit(columns, rows);
  const pane = { width: pane_width, height: Math.floor(pane_width / aspect) };
  const step_x = pane.width + gap;
  const step_y = pane.height + gap;
  const origins = !stacked ? Array.from({ length: count }, (_, i) => ({ left: i * step_x, top: 0 }))
    : count === 2 ? [{ left: 0, top: 0 }, { left: 0, top: step_y }]
    // the videos on top, their difference (the middle pane) under them
    : [{ left: 0, top: 0 }, { left: Math.round(step_x / 2), top: step_y }, { left: step_x, top: 0 }];
  return {
    pane,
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
