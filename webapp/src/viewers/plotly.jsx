import { useId, useMemo } from "react";
import { useQueries, useQuery } from "@tanstack/react-query";
import { Colors } from "@blueprintjs/core";

import { usePrefsStore } from "../stores/prefs";
import { fileQuery } from "../api/queries";
import { usePreloadPlotly } from "../components/Plot";
import PlotComparison from "./plotly/PlotComparison";
import { ViewerError, ViewerLoading } from "./ViewerStates";
import { plot_height } from "./loadingRoom";
import { OUTPUT_FRAME_SANDBOX } from "./htmlDocument";
import { run_file_url } from "../utils/paths";
import { plot_color } from "../design/sideColors";
import { useIsDark } from "../design/theme";
import { useLabels } from "../comparison/useComparison";
import { useSiteConfig } from "../hooks/server";
import { plot_frames } from "./moment";
import { px, useRoom } from "./room";


// The Plotly figures of a run, compared with those of its references: plotly/ decides how, and draws them. This loads
// the files, and finds how wide the figures can be. Files are cached: switching between views doesn't fetch them again

const no_others = [];
// TanStack Query keeps the same array while the files are the same
const files_of = queries => queries.map(({ data, isPending, isFetching }) => ({ data, is_loading: isPending && isFetching }));

// others: the references shown together with the one compared (see OutputCard), with their run and its files.
// name, project, config: of the visualization, to remember how people want to see it. config_path: its path in
// qaboard.yaml when it isn't the file's, e.g. for logged media.
// frame_axis: whether the horizontal axes are frames of the run's videos, when their titles don't say it (plotly/frames.js).
const PlotlyViewer = ({ output_new, output_ref, others = no_others, path, path_ref = path, path_groundtruth, style, side_by_side, layout, labels: labels_, project, config, name, config_path, frame_axis, moment, manifests, onControlsChange }) => {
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
  usePreloadPlotly(can_fetch);
  const has_ref = !!output_ref;
  const url = (output, file) => can_fetch ? run_file_url(output, file) : undefined;
  const query_new = useQuery(fileQuery(url(output_new, path), { is_running: output_new?.is_running }));
  // we don't really care about errors for reference / groundtruth outputs
  const query_ref = useQuery(fileQuery(url(output_ref, path_ref), { is_running: output_ref?.is_running }));
  const query_groundtruth = useQuery(fileQuery(url(output_new, path_groundtruth), { is_running: output_new?.is_running }));
  // the runs that aren't there, or don't have the file, aren't compared: a note says so
  const has_file = other => !!other.output?.output_dir_url && !!other.manifest?.[path];
  const files_others = useQueries({
    combine: files_of,
    queries: others.map(other => fileQuery(has_file(other) ? url(other.output, path) : undefined, { is_running: other.output?.is_running })),
  });
  const url_new = url(output_new, path);
  const url_ref = url(output_ref, path_ref);
  const figure_new = query_new.data, figure_ref = query_ref.data, figure_groundtruth = query_groundtruth.data;
  const sides = useMemo(() => [
    { id: 'new', label: labels.new, color: plot_color(labels.colors.new, is_dark), figure: figure_new, url: url_new },
    ...(figure_ref ? [{ id: 'reference', label: labels.reference, color: plot_color(labels.colors.reference, is_dark), figure: figure_ref, url: url_ref }] : []),
    ...others.flatMap((other, i) => files_others[i]?.data
      ? [{ id: `reference ${other.id ?? other.key}`, label: other.label, color: plot_color(other.color, is_dark), figure: files_others[i].data, url: run_file_url(other.output, path) }]
      : []),
    ...(figure_groundtruth ? [{ id: 'groundtruth', label: 'Ground truth', color: Colors.GREEN2, figure: figure_groundtruth, url: path_groundtruth }] : []),
  ], [labels, is_dark, figure_new, figure_ref, figure_groundtruth, others, files_others, url_new, url_ref, path, path_groundtruth]);

  if (is_html) {
    // as wide as the configured width, narrower to fit side by side in the card: a fixed width would make the run's
    // card grow to fit both figures at full width (OutputCard's minWidth), wider than the page
    const frame_style = { border: "none", flex: "1 1 0", minWidth: 0, width: "100%", maxWidth: width };
    return <div style={{display: "flex"}}>
        <iframe title={labels.new} scrolling="no" style={frame_style} sandbox={sandbox} src={run_file_url(output_new, path)} height={height}></iframe>
        {has_ref &&
        <iframe title={labels.reference} scrolling="no" style={frame_style} sandbox={sandbox} src={run_file_url(output_ref, path_ref)} height={height}></iframe>
        }
    </div>
  }

  // we wait for all the files
  const is_loading = [query_new, query_ref, query_groundtruth].some(q => q.isPending && q.isFetching)
    || files_others.some(file => file.is_loading) || others.some(other => other.loading);
  if (!can_fetch) return ruler;
  if (is_loading || query_new.isPending) return <>{ruler}<ViewerLoading height={plot_height(layout)}/></>;
  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>

  return <>
    {ruler}
    <PlotComparison
      sides={sides}
      missing={[...(has_ref && !figure_ref ? [labels.reference] : []), ...others.filter((other, i) => !files_others[i]?.data).map(other => other.label)]}
      width={fit(px(width, 840, room))}
      room={style?.width ? undefined : room}
      fit={fit}
      layout={layout}
      side_by_side={side_by_side}
      project={project}
      // the choice is for all the runs, and all the files of a visualization (e.g. one per frame)
      plot={name ?? path}
      name={name}
      path={config_path ?? path}
      config={config}
      group={together ? `plotly:${path}` : `plotly-card:${card_id}:${url_new}:${url_ref}`}
      together={together}
      frames={plot_frames({ output: output_new, manifest: manifests?.new, moment, axis: frame_axis, onControlsChange })}
      is_dark={is_dark}
    />
  </>;
}

export default PlotlyViewer;
