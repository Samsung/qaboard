// The order of the visualizations on the runs' cards. By default: what the app adds by itself (runView.js), then
// qaboard.yaml's, then those added from the web app. People can choose theirs, per project, in the View options: a list of
// names, in their preferences (`visualizationsOrder` in stores/prefs.js), not in links.
//
// The list can be out of date: a run has something others don't, qaboard.yaml changed... What it doesn't name goes after
// the visualization it follows by default. What it names and isn't there keeps its place, for the pages that have it.

export const view_key = view => view.name || view.path;

// All the names, those of `saved` that aren't in `names` included
const merged_order = (names, saved) => {
  const merged = [...new Set(saved)];
  names.forEach((name, index) => {
    if (merged.includes(name)) return;
    merged.splice(index === 0 ? 0 : merged.indexOf(names[index - 1]) + 1, 0, name);
  });
  return merged;
};

const has_order = saved => Array.isArray(saved) && saved.length > 0;

// views: in the default order. Returns the same array when people chose nothing
export const order_views = (views, saved) => {
  if (!has_order(saved) || views.length < 2) return views;
  const order = new Map(merged_order(views.map(view_key), saved).map((name, index) => [name, index]));
  return [...views].sort((a, b) => order.get(view_key(a)) - order.get(view_key(b)));
};

// The order to save once `name` takes the place of `target`: before it when it moves up, after it when it moves down.
// undefined: the default order again. views: in the default order
export const move_view = (views, saved, name, target) => {
  const names = [...new Set(views.map(view_key))];
  const order = has_order(saved) ? merged_order(names, saved) : names;
  const [from, to] = [order.indexOf(name), order.indexOf(target)];
  if (from < 0 || to < 0) return saved;
  const moved = order.toSpliced(from, 1).toSpliced(to, 0, name);
  return moved.length === names.length && moved.every((other, index) => other === names[index]) ? undefined : moved;
};
