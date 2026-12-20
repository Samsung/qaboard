import { useCallback, useEffect, useId, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import link_icon from "@blueprintjs/icons/lib/esm/generated/16px/paths/link";
import unlink_icon from "@blueprintjs/icons/lib/esm/generated/16px/paths/unlink";

import Plot, { relayoutPlotLikeUsers } from "../components/Plot";
import { createPlotMember } from "./plotlySync";
import { usePrefsStore } from "../stores/prefs";
import { fileQuery } from "../api/queries";
import { overlay } from "./plotlyOverlay";
import { ViewerError } from "./ViewerStates";
import { OUTPUT_FRAME_SANDBOX } from "./htmlDocument";
import { plot_color } from "../sideColors";
import { useIsDark } from "../theme";
import { useLabels, useSiteConfig } from "../hooks";


// TODO: add magic to e.g. compare tables with a diff

// Files are cached: switching between views doesn't fetch them again
//
// Zoom and pan survive redraws (a running run's refresh, the theme...) until the figure changes: its uirevision is
// the file it shows. The new run's figure and the reference's zoom together, and, unless users unlink them with the
// mode bar's button, so do the figures of the same file in the other cards (plotlySync.js).


// A figure that zooms and pans with the others of its group
const SyncedPlot = ({ group, ...props }) => {
  const [member] = useState(() => createPlotMember({ relayout: relayoutPlotLikeUsers }));
  const graph_div = useRef(null);
  const drawn = (figure, gd) => {
    graph_div.current = gd;
    member.drawn(gd, group);
  };
  useEffect(() => {
    if (graph_div.current) member.drawn(graph_div.current, group);
    return () => member.detach();
  }, [member, group]);
  return <Plot {...props} onInitialized={drawn} onUpdate={drawn} onRelayout={event => member.relayouted(event)}/>;
};

// The mode bar's button that links or unlinks the figures of a file across cards
const link_button = together => ({
  name: 'qaboard-zoom-together',
  title: together
    ? "Zooms with this file's plots in the other cards: click to zoom it on its own"
    : "Zooms on its own: click to zoom it with this file's plots in the other cards",
  icon: { width: 16, height: 16, path: (together ? link_icon : unlink_icon).join(' ') },
  click: () => usePrefsStore.getState().setPlotsZoomTogether(!together),
});


const px = (value, fallback) => parseFloat(String(value ?? fallback).replace(/px$/, ''));

// Figures are drawn at a fixed width (Plotly's layout.width), and the card grows to fit them (OutputCard's minWidth):
// on phones, the width configured (outputs.style.width) or saved in the figure would be wider than the page. They
// are no wider than the room the card has, measured by an empty line above them (it adds nothing to the card's
// width), or, until it's measured, than the window.
const window_room = () => Math.max(280, (window.innerWidth || 840) - 48);
const useRoom = () => {
  const [room, setRoom] = useState(0);
  // a callback ref: the line is a new element when the figures replace the loading state
  const ref = useCallback(element => {
    if (!element) return undefined;
    const measure = () => setRoom(element.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, room > 0 ? room : window_room()];
};


const PlotlyViewer = ({ output_new, output_ref, path, path_ref = path, path_groundtruth, style, side_by_side = true, layout, labels: labels_ }) => {
  const labels = useLabels(labels_);
  const is_dark = useIsDark();
  const together = usePrefsStore(state => state.plotsZoomTogether !== false);
  const card_id = useId();
  // by default 840px; the configuration's or the figure's width otherwise, but never wider than the card's room
  const [room_ref, room] = useRoom();
  const fit = width => typeof width === 'number' ? Math.min(width, room) : width;
  const ruler = <div ref={room_ref} aria-hidden style={{ height: 0 }}/>;
  const width = style?.width || `${Math.min(840, room)}px`;
  const height = style?.height || '525';

  // plotly can be saved as embeddable stand-alone html. If the server isolates the runs' HTML (sandbox_html), its
  // scripts run sandboxed, in an origin of their own
  const { sandbox_html } = useSiteConfig();
  const sandbox = sandbox_html ? OUTPUT_FRAME_SANDBOX : undefined;
  const is_html = !!path && path.endsWith('.html');
  const can_fetch = !!output_new?.output_dir_url && !!path && !is_html;
  const has_ref = !!output_ref;
  const url = (output, file) => can_fetch && output?.output_dir_url && file ? `${output.output_dir_url}/${file}` : undefined;
  const query_new = useQuery(fileQuery(url(output_new, path), { is_running: output_new?.is_running }));
  // we don't really care about errors for reference / groundtruth outputs
  const query_ref = useQuery(fileQuery(url(output_ref, path_ref), { is_running: output_ref?.is_running }));
  const query_groundtruth = useQuery(fileQuery(url(output_new, path_groundtruth), { is_running: output_new?.is_running }));

  if (is_html) {
    // as wide as the configured width, narrower to fit side by side in the card: a fixed width would make the run's
    // card grow to fit both figures at full width (OutputCard's minWidth), wider than the page
    const frame_style = { border: "none", flex: "1 1 0", minWidth: 0, width: "100%", maxWidth: width };
    return <div style={{display: "flex"}}>
        <iframe title={labels.new} scrolling="no" style={frame_style} sandbox={sandbox} src={`${output_new.output_dir_url}/${path}`} height={height}></iframe>
        {has_ref &&
        <iframe title={labels.reference} scrolling="no" style={frame_style} sandbox={sandbox} src={`${output_ref.output_dir_url}/${path_ref}`} height={height}></iframe>
        }
    </div>
  }

  const queries = { new: query_new, ref: query_ref, groundtruth: query_groundtruth };
  // we wait for all the files
  const is_loading = Object.values(queries).some(q => q.isPending && q.isFetching);
  if (!can_fetch || is_loading || query_new.isPending) return ruler;
  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>

  const data = {};
  for (const [label, query] of Object.entries(queries)) {
    if (query.data)
      data[label] = query.data.data ?? [];
  }
  const layout_new = query_new.data?.layout ?? {};
  const width_full = fit(px(width, '840px'));
  // Plotly changes the layouts it's given (e.g. to the ranges users zoom to): each figure gets its own copy, else
  // they would share the zoom of the last one drawn, and the cached file would change
  const own = layout => structuredClone(layout);
  const url_new = url(output_new, path);
  const url_ref = url(output_ref, path_ref);
  const group = together ? `plotly:${path}` : `plotly-card:${card_id}:${url_new}:${url_ref}`;
  const config = { modeBarButtonsToAdd: [link_button(together)] };
  const synced = { group, config, revision: together ? 'together' : 'own' };

  if (!side_by_side) {
    // the plot's and the configuration's widths win, like before
    const layout_ = {
      width: width_full,
      ...layout_new,
      ...layout,
    };
    const merged_layout = own({
      ...layout_,
      width: fit(layout_.width),
      xaxis: { ...layout_.xaxis, automargin: true },
      yaxis: { ...layout_.yaxis, automargin: true },
      legend: { ...layout_.legend, traceorder: 'reversed' },
      uirevision: `${url_new} ${url_ref ?? ''}`,
    });
    // named and colored like the labels compared, e.g. "ISP v2 | p99"; without names, "new | p99" and "ref | p99"
    const traces = overlay(data, has_ref, {
      names: { new: labels.new, ref: labels.reference },
      colors: { new: `${plot_color(labels.colors.new, is_dark)}dd`, ref: `${plot_color(labels.colors.reference, is_dark)}dd` },
    });
    if (traces.length === 0)
      return ruler;
    return <>{ruler}<SyncedPlot data={traces} layout={merged_layout} {...synced}/></>;
  }

  const layout_ = {
    ...layout_new,
    ...layout,
  };
  const merged_layout = {
    ...layout_,
    xaxis: { ...layout_.xaxis, automargin: true },
    yaxis: { ...layout_.yaxis, automargin: true },
    // on phones, halves would be unreadable: the new run's and the reference's figures show one under the other
    width: data.ref && room >= 600 ? (width_full / 2 - 40) : width_full,
  };
  return <>
    {ruler}
    <SyncedPlot key="new" data={data.new} layout={own({ ...merged_layout, uirevision: url_new })} {...synced}/>
    {!!data.ref && <SyncedPlot key="ref" data={data.ref} layout={own({ ...merged_layout, uirevision: url_ref })} {...synced}/>}
  </>
}

export default PlotlyViewer;
