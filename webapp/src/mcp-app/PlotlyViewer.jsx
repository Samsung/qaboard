// Plotly figures, the reference's curves on the same axes like in the web app. Plotly is larger than all the app: it comes
// from QA-Board when a figure shows (build/mcp-app-plotly.js, vite.mcp-app.config.js). Hosts that don't let the app's frame
// reach QA-Board, and servers without the file: `fallback`, what the tools say of the figure.
import { useEffect, useMemo, useRef, useState } from "react";

import { comparison_plan } from "../viewers/plotly/compare";
import { is_opaque, is_dark_color } from "../viewers/plotly/styles";
import { layout_value, traces_of } from "../viewers/plotly/figure";
import { merge_figures } from "../viewers/plotly/merge";
import { isDark, useHost } from "./host";
import { useWidth } from "./charts";
import { Choice, Loading } from "./ui";

const FILE = "/mcp-app-plotly.js";
const loads = new Map();
function load(origin) {
  if (window.Plotly) return Promise.resolve(window.Plotly);
  if (!/^https?:\/\/[^/]+$/.test(origin ?? "")) return Promise.reject(new Error("QA-Board's address isn't known"));
  if (!loads.has(origin)) loads.set(origin, new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = `${origin}${FILE}`;
    // a web app without the file answers its page: a script that isn't one
    script.addEventListener("load", () => window.Plotly ? resolve(window.Plotly) : reject(new Error("this QA-Board doesn't have it")));
    script.addEventListener("error", () => { loads.delete(origin); reject(new Error("this client blocks it, or this QA-Board is older")); });
    document.head.append(script);
  }));
  return loads.get(origin);
}

const parsed = content => {
  if (typeof content !== "string") return {};
  try {
    const figure = JSON.parse(content);
    if (!figure || typeof figure !== "object" || !traces_of(figure).length) throw new Error("no traces");
    return { figure };
  } catch (error) { return { error }; }
};

// Figures from Plotly.py say they are white: in the dark, their background is the page's, unless the figure itself chose
function themed({ data, layout }, dark, width) {
  const own = key => layout?.[key] !== undefined;
  const background = layout_value(layout, "plot_bgcolor");
  const repaint = dark && !own("plot_bgcolor") && !own("paper_bgcolor") && !(is_opaque(background) && is_dark_color(background));
  const next = { ...layout, width, height: Math.min(900, Number(layout?.height) || 440), autosize: false };
  if (repaint || (!own("paper_bgcolor") && !layout?.template)) {
    const [text, grid] = dark ? ["#d4d4d4", "#404040"] : ["#44403c", "#e7e5e4"];
    Object.assign(next, { paper_bgcolor: "rgba(0,0,0,0)", plot_bgcolor: "rgba(0,0,0,0)", font: { color: text, ...layout?.font } });
    for (const key of new Set(["xaxis", "yaxis", ...Object.keys(layout ?? {}).filter(key => /^[xy]axis\d*$/.test(key))])) next[key] = { gridcolor: grid, zerolinecolor: grid, linecolor: grid, ...layout?.[key] };
  }
  return { data, layout: next };
}

function Plot({ Plotly, figure, width, dark, label }) {
  const element = useRef(null);
  const [failed, setFailed] = useState(null);
  useEffect(() => {
    const div = element.current;
    // Plotly changes what it's given
    const { data, layout } = structuredClone(themed(figure, dark, width));
    // (it's asynchronous, and throws too)
    Promise.resolve().then(() => Plotly.react(div, data, { ...layout, uirevision: "same" }, { displaylogo: false, responsive: false, showLink: false, modeBarButtonsToRemove: ["sendDataToCloud", "toImage"] })).catch(error => setFailed(error));
  }, [Plotly, figure, width, dark]);
  useEffect(() => { const div = element.current; return () => Plotly.purge(div); }, [Plotly]);
  return <>{failed && <div className="qa-note">Plotly can't draw this figure: {failed.message}</div>}<div ref={element} role="img" aria-label={label}/></>;
}

export function PlotlyViewer({ text, ref_text, labels, origin, path, fallback, unreadable }) {
  const [ref, width] = useWidth();
  const dark = isDark(useHost().context);
  const now = useMemo(() => parsed(text), [text]), reference = useMemo(() => parsed(ref_text), [ref_text]);
  const [state, setState] = useState({});
  const [chosen, setChosen] = useState(undefined);
  const readable = !now.error;
  useEffect(() => {
    if (!readable) return undefined;
    let current = true;
    load(origin).then(Plotly => current && setState({ Plotly }), error => current && setState({ error }));
    return () => { current = false; };
  }, [origin, readable]);
  const plan = useMemo(() => now.figure && comparison_plan([now, reference].map(side => side.figure).filter(Boolean), { choice: chosen }), [now, reference, chosen]);
  const both = useMemo(() => {
    if (!now.figure || !reference.figure || plan.view !== "overlay") return null;
    const sides = [["new", labels.new, now], ["reference", labels.reference, reference]].map(([id, label, { figure }]) => ({ id, label, color: labels.colors[id][dark ? "hex_dark" : "hex"], figure }));
    return merge_figures(sides, { background: dark ? "#1c1c1c" : "#ffffff" });
  }, [now, reference, plan, labels.new, labels.reference, labels.colors, dark]);
  if (now.error) return unreadable(now.error.message);
  if (state.error) return <>
    <div className="qa-note">Plotly couldn't be loaded from QA-Board ({state.error.message}): what changed in the figure instead.</div>
    <div className="qa-instead">{fallback}</div>
  </>;
  const side = (figure, name, dot) => <div className="qa-plotly-side"><div className="qa-small"><span className={`qa-dot ${dot}`}/> {name}</div>
    <Plot Plotly={state.Plotly} figure={figure} width={reference.figure && width > 680 ? Math.floor((width - 12) / 2) : width} dark={dark} label={`${path}, ${name}`}/></div>;
  return <div ref={ref} className="qa-plotly">
    {reference.figure && plan.can_overlay && <div className="qa-row qa-table-bar"><Choice label="How the figures are compared" value={plan.view} onChange={setChosen} options={[["overlay", "Same axes"], ["side-by-side", "Side by side"]]}/>
      {both && <span className="qa-muted qa-small">{labels.reference} is dashed, or lighter</span>}</div>}
    {reference.error && <div className="qa-note">The reference's figure can't be read: {reference.error.message}</div>}
    {!state.Plotly ? <Loading what="Plotly"/> : both ? <Plot Plotly={state.Plotly} figure={both} width={width} dark={dark} label={path}/>
      : <div className="qa-plotly-sides">{side(now.figure, labels.new, "qa-dot-new")}{reference.figure && side(reference.figure, labels.reference, "qa-dot-reference")}</div>}
  </div>;
}

export default PlotlyViewer;
