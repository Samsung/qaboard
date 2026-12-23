// Where things go in Tiles and Rows. Pure functions.

// Which way an arrow goes in a grid of `columns`, from the tile `index`: how many places after it, or 0 to stay.
// `counts`: the tiles of each section, that starts on its own line. Up and down keep the column, or go to the last tile
// of a shorter line.
export const grid_step = ({ key, index, counts, columns }) => {
  if (key === 'ArrowLeft') return index > 0 ? -1 : 0;
  const total = counts.reduce((sum, count) => sum + count, 0);
  if (key === 'ArrowRight') return index < total - 1 ? 1 : 0;
  const down = key === 'ArrowDown';
  if (!down && key !== 'ArrowUp') return 0;
  // [the line's first tile, how many it has]
  const lines = [];
  let start = 0;
  for (const count of counts) {
    for (let first = 0; first < count; first += columns) lines.push([start + first, Math.min(columns, count - first)]);
    start += count;
  }
  const line = lines.findIndex(([first, length]) => index >= first && index < first + length);
  const next = lines[line + (down ? 1 : -1)];
  if (line < 0 || !next) return 0;
  const column = index - lines[line][0];
  return next[0] + Math.min(column, next[1] - 1) - index;
};

// The columns of Rows, in px
export const row_columns = { name: 190, reason: 165, gap: 16, thumbnail: 64 };
// Narrower than this, a row's name and reason are on two lines, without metrics
export const two_lines_below = 480;
// Narrower than this, e.g. next to the run pane, the name's end matters more than how many other metrics changed
export const narrow_below = 760;

// How many of the metrics' columns (`widths`, the most important first) fit next to the run's name and why it matters
export const fitting_metrics = ({ width, widths, thumbnail }) => {
  if (width < two_lines_below) return 0;
  const { name, reason, gap } = row_columns;
  let room = width - name - reason - 3 * gap - (thumbnail ? row_columns.thumbnail : 0);
  let count = 0;
  for (const metric of widths) {
    room -= metric + gap;
    if (room < 0) break;
    count += 1;
  }
  return count;
};
