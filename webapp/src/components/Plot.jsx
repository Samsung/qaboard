// Plotly is ~1MB gzipped: it is only downloaded when a plot is rendered.
import { lazy, Suspense, useEffect, useState } from "react";
import { Spinner } from "@blueprintjs/core";

const PlotlyPlot = lazy(() => import("./PlotlyPlot"));
// For viewers that load files to plot: Plotly arrives with them, not after. When it fails, showing the plot asks again
export const usePreloadPlotly = (will_plot = true) => useEffect(() => {
  if (will_plot) import("./PlotlyPlot").catch(() => {});
}, [will_plot]);
// To show or hide a plot's hover label, e.g. from the keyboard. Plotly is loaded by then: the plot is drawn
export const hoverPlot = (gd, where, subplot) => import("./PlotlyPlot").then(m => m.hover(gd, where, subplot));
export const unhoverPlot = gd => import("./PlotlyPlot").then(m => m.unhover(gd));
// Changes attributes of a drawn plot's traces without drawing it again from scratch, e.g. { opacity: [1, 0.1] }
// It happens a little later. update: or a function called then, that says what to change by that time (null: nothing)
export const restylePlot = (gd, update) => import("./PlotlyPlot").then(m => {
  const change = typeof update === 'function' ? update() : update;
  return change ? m.restyle(gd, change) : undefined;
});
// Changes a drawn plot's layout as if users had, e.g. zoomed: like their own zoom, it survives redraws (uirevision)
export const relayoutPlotLikeUsers = (gd, update) => import("./PlotlyPlot").then(m => m.relayoutLikeUsers(gd, update));
// ...and its traces: hidden or shown, like a click on its legend does. traces: their indices
export const restylePlotLikeUsers = (gd, update, traces) => import("./PlotlyPlot").then(m => m.restyleLikeUsers(gd, update, traces));
export const downloadPlot = (figure, options) => import("./PlotlyPlot").then(m => m.download(figure, options));

// Same size as the plot, so that the page doesn't jump when it shows
const Placeholder = ({ style, layout }) => <div style={{ width: layout?.width, height: layout?.height, ...style, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
  <Spinner size={16} aria-label="Loading the plot"/>
</div>

// The layout's height, as it was given: Plotly removes it from the layout when it follows its container's width. Without a
// height here the plot would have none once it redraws, and cover what's under it
const useHeight = layout => {
  const [given, setGiven] = useState({ layout, height: layout?.height });
  if (given.layout === layout) return given.height;
  setGiven({ layout, height: layout?.height });
  return layout?.height;
};

const Plot = ({ style, ...props }) => {
  const height = useHeight(props.layout);
  return <Suspense fallback={<Placeholder style={{ height, ...style }} layout={props.layout}/>}>
    <PlotlyPlot {...props} style={{ height, ...style }}/>
  </Suspense>;
};

export default Plot;
