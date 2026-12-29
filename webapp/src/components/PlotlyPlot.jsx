// The prebuilt bundle is already minified, it keeps our builds fast
import Plotly from "plotly.js/dist/plotly.min.js";
import createPlotlyComponent from "react-plotly.js/factory";
import { useIsDark } from "../design/theme";
import { useIsPhone } from "../sider/siderState";

// Plotly draws synchronously. When many plots change at once (e.g. switching the reference on the commit page),
// react-plotly.js would draw them all in one long task, and the page would freeze until they're done. We draw them
// one per task instead: the page shows the rest of the change first, and stays responsive.
const queue = [];
let scheduled = false;
const schedule = () => {
  if (scheduled || queue.length === 0) return;
  scheduled = true;
  setTimeout(drawNext);
};
const drawNext = () => {
  scheduled = false;
  queue.shift()();
  schedule();
};
// Plotly's logo is a link, a stop for the Tab key, that only has a picture: screen readers read its address
const name_logo = gd => gd.querySelector?.('a.plotlyjsicon')?.setAttribute('aria-label', 'Produced with Plotly.js');
const react = (gd, figure) => new Promise((resolve, reject) => {
  queue.push(() => {
    // unmounted while waiting
    if (!gd.isConnected) return resolve(gd);
    try {
      const drawn = Plotly.react(gd, figure);
      name_logo(gd);
      resolve(drawn);
    } catch (error) {
      reject(error);
    }
  });
  schedule();
});

const BasePlot = createPlotlyComponent({ ...Plotly, react });

// Since plotly.js@3, titles must be objects ({text, font...}).
// Users' output files and older code may still use strings or `titlefont`, so we upgrade them in-place.
// It's idempotent, and in-place like plotly.js itself to avoid triggering re-renders.
const upgradeTitle = obj => {
  if (obj === null || typeof obj !== "object") return;
  if (typeof obj.title === "string" || typeof obj.title === "number")
    obj.title = { text: obj.title };
  if (obj.titlefont !== undefined) {
    obj.title = { ...obj.title, font: obj.titlefont };
    delete obj.titlefont;
  }
};

const is_axis = key => /^[xyz]axis\d*$/.test(key) || /^(scene|polar|ternary|coloraxis)\d*$/.test(key);

export const upgradeFigure = (data, layout) => {
  if (layout && typeof layout === "object") {
    upgradeTitle(layout);
    Object.entries(layout).forEach(([key, value]) => {
      if (!is_axis(key) || !value || typeof value !== "object") return;
      upgradeTitle(value);
      Object.entries(value).forEach(([subkey, subvalue]) => is_axis(subkey) && upgradeTitle(subvalue));
      upgradeTitle(value.colorbar);
    });
  }
  (Array.isArray(data) ? data : []).forEach(trace => {
    upgradeTitle(trace?.colorbar);
    upgradeTitle(trace?.marker?.colorbar);
    upgradeMapbox(trace, layout);
  });
};

// plotly.js@4 removed the Mapbox traces: their MapLibre equivalents take the same attributes (but not Mapbox's styles)
const mapbox_traces = { scattermapbox: "scattermap", choroplethmapbox: "choroplethmap", densitymapbox: "densitymap" };
const upgradeMapbox = (trace, layout) => {
  if (!trace || typeof trace !== "object" || !mapbox_traces[trace.type]) return;
  trace.type = mapbox_traces[trace.type];
  const subplot = trace.subplot ?? "mapbox";
  trace.subplot = subplot.replace(/^mapbox/, "map");
  if (layout && typeof layout === "object" && layout[subplot] !== undefined && layout[trace.subplot] === undefined) {
    layout[trace.subplot] = layout[subplot];
    delete layout[subplot];
  }
};

// In the dark theme, figures that don't pick their own colors get readable defaults (Blueprint's dark palette)
const axis = { gridcolor: "#383e47", zerolinecolor: "#5f6b7c", linecolor: "#5f6b7c" };
export const dark_template = {
  layout: {
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
    font: { color: "#d3d8de" },
    xaxis: axis, yaxis: axis,
    scene: { xaxis: axis, yaxis: axis, zaxis: axis },
    polar: { bgcolor: "rgba(0,0,0,0)", radialaxis: axis, angularaxis: axis },
    legend: { bgcolor: "rgba(0,0,0,0)" },
    hoverlabel: { bgcolor: "#2f343c", bordercolor: "#5f6b7c", font: { color: "#f6f7f9" } },
    modebar: { bgcolor: "rgba(0,0,0,0)", color: "#abb3bf", activecolor: "#f6f7f9" },
  },
  data: {
    // white by default, under the light text
    table: [{ header: { fill: { color: "#2f343c" }, line: { color: "#5f6b7c" } }, cells: { fill: { color: "rgba(0,0,0,0)" }, line: { color: "#5f6b7c" } } }],
  },
};

// In-place too: we only set or remove our own template
export const applyTemplate = (layout, dark) => {
  if (!layout || typeof layout !== "object") return;
  if (dark && layout.template === undefined)
    layout.template = dark_template;
  else if (!dark && layout.template === dark_template)
    delete layout.template;
};

// Shows the hover label as if the pointer were at {xval} (in data coordinates: milliseconds on date axes),
// or for these points: [{curveNumber, pointNumber}]. E.g. from the keyboard. subplot: 'x2y2', else the first
export const hover = (gd, where, subplot) => gd.isConnected ? Plotly.Fx.hover(gd, where, subplot) : undefined;
export const unhover = gd => gd.isConnected ? Plotly.Fx.unhover(gd) : undefined;
export const restyle = (gd, update) => gd.isConnected ? Plotly.restyle(gd, update) : undefined;
// Plotly keeps the edits users make (zoom, pan...) across redraws with the same uirevision: this one is kept like theirs.
// Plotly's own mouse handlers do the same (plot_api.js' guiEdit), with a private function it doesn't export.
const like_users = edit => (gd, ...args) => {
  if (!gd.isConnected || !gd._fullLayout) return undefined;
  gd._fullLayout._guiEditing = true;
  try {
    return edit(gd, ...args);
  } finally {
    gd._fullLayout._guiEditing = false;
  }
};
export const relayoutLikeUsers = like_users((gd, update) => Plotly.relayout(gd, update));
export const restyleLikeUsers = like_users((gd, update, traces) => Plotly.restyle(gd, update, traces));

// Saves a figure ({ data, layout }) that may not be on the page as a PNG, twice its size: sharp in slides
export const download = (figure, { filename, width, height }) => {
  upgradeFigure(figure.data, figure.layout);
  return Plotly.downloadImage(figure, { format: "png", scale: 2, filename, width, height });
};

// Since plotly.js@4 the mode bar has an "Upload to Cloud" button by default: it would send the data to Plotly's servers.
// On phones there is no mode bar, whatever the viewer asks: a tap shows it and it stays, over the figure's title and
// legend, its buttons too small for fingers. Figures still zoom with a drag, and a double tap resets them.
export const plotConfig = (config, phone = false) => ({ showSendToCloud: false, ...config, ...(phone ? { displayModeBar: false } : {}) });

const PlotlyPlot = props => {
  const dark = useIsDark();
  const phone = useIsPhone();
  upgradeFigure(props.data, props.layout);
  applyTemplate(props.layout, dark);
  // react-plotly.js only updates unchanged figures on a new revision
  const revision = `${props.revision ?? ''}-${dark ? 'dark' : 'light'}`;
  return <BasePlot {...props} config={plotConfig(props.config, phone)} revision={revision}/>;
};

export default PlotlyPlot;
