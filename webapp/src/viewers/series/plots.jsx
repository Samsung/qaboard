// What the views of many runs' series share: the Summary's comparison of a batch (../SeriesComparison.jsx) and the
// Runs page (src/runs/RunsPlots.jsx). One plot per series, a line per run.
import { useRef } from "react";

import Plot, { restylePlot } from "../../components/Plot";
import { fileQuery } from "../../api/queries";
import { run_file_url } from "../../utils/paths";
import { REFRESH_INTERVAL, parse_file, plot_config, plot_layout } from "./SeriesOptions";
import { highlight_update, is_highlighted } from "./comparison";

export const SERIES_FILE = 'series.json';
export const PLOT_WIDTH = 460;
export const PLOT_HEIGHT = 300;

// runs whose file isn't series are left out
const parse = text => parse_file(text).model;

// A run's series, the file made for plots (qaboard/series.py), refreshed while it runs
export const series_query = output => ({
  ...fileQuery(run_file_url(output, SERIES_FILE), { is_running: output?.is_running, responseType: 'text' }),
  select: parse,
  // runs without series: no file
  retry: false,
  refetchInterval: output?.is_running ? REFRESH_INTERVAL : false,
});

// with many runs, a label with every run's value hides the plot: only the closest
// register: tells the comparison the plot's element once Plotly drew it, or drew it again, null when it is removed
// axis: the horizontal axis of the traces (comparison.js runs_axis)
export const ComparisonPlot = ({ name, traces, options, axis, many, register, width = PLOT_WIDTH, height = PLOT_HEIGHT }) => <Plot
  data={traces}
  layout={plot_layout(name, options, { width, height, hovermode: many ? 'closest' : 'x unified', axis })}
  config={plot_config}
  onInitialized={(_, element) => register(element)}
  onUpdate={(_, element) => register(element)}
  onPurge={() => register(null)}
/>;

// The run under the pointer, e.g. in a list: its lines come forward in every plot. Not React state: Plotly restyles
// the plots that are drawn, instead of React drawing them all again each time the pointer moves.
// Plots drawn again meanwhile, e.g. as a run logs more, come back as if nothing was highlighted: they're restyled again.
// [highlight(id or null), register(key) => element => ...]
export const useHighlight = () => {
  const plots = useRef(new Map());
  const highlighted = useRef(null);
  // a run that isn't plotted, e.g. people clicked it to hide it: the others don't stay faded
  const shown = () => [...plots.current.values()].some(({ data }) => data.some(trace => trace.run === highlighted.current)) ? highlighted.current : null;
  // Plotly takes tens of milliseconds to restyle a plot, a little after we ask, and tells register() about each: a plot
  // waits once, whatever happens meanwhile, for the run under the pointer by then. Else each plot restyled asks again
  // for those still waiting, some for a run the pointer left, and the page freezes for seconds.
  const waiting = useRef(new Set());
  const restyle_all = () => plots.current.forEach(element => {
    // (a plot that was removed has no data anymore)
    if (!element.data || waiting.current.has(element) || is_highlighted(element.data, shown())) return;
    waiting.current.add(element);
    restylePlot(element, () => {
      waiting.current.delete(element);
      return !element.data || is_highlighted(element.data, shown()) ? null : highlight_update(element.data, shown());
    });
  });
  const highlight = id => {
    highlighted.current = id;
    restyle_all();
  };
  const register = key => element => {
    if (!element) return void plots.current.delete(key);
    plots.current.set(key, element);
    // Plotly tells us when it applied our own changes too: nothing is left to do then
    restyle_all();
  };
  return [highlight, register];
};
