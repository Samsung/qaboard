// What a run logged while it ran, e.g. a training's loss at each step (run.log() in Python, see qaboard/series.py):
// one plot per series, the reference run's on the same axes, dashed. While the run goes on, the plots follow it.
import { lazy, Suspense, useMemo, useState } from "react";
import { is_running } from "../runStatus";
import { useQuery } from "@tanstack/react-query";
import { Button, Classes, InputGroup, Tag } from "@blueprintjs/core";

import Plot from "../components/Plot";
import { fileQuery } from "../api/queries";
import { ViewerError, ViewerLoading } from "./ViewerStates";
import { STEP_CURSOR_COLOR, plot_colors } from "../sideColors";
import { useIsDark } from "../theme";
import { useLabels } from "../hooks";
import { axis_choices, format_duration, is_curve, plot_axis, smooth, sorted_keys, x_values } from "./series/series";
import { mediaStepFor } from "./media/media";
import { moment_at, moment_of } from "./moment";
import { useMediaModel } from "./media/useMediaModel";
import { useWidth } from "./audio/hooks";
import { SYSTEM_METRICS_FILE } from "./runView";
import { REFRESH_INTERVAL, SeriesOptions, parse_file, plot_config, plot_layout, useSeriesOptions } from "./series/SeriesOptions";
import { Callout } from "../components/headings";

const LoadableTextViewer = lazy(() => import('./textViewer'));

// Plots are drawn one after the other: runs with hundreds of series show the first ones, and the others on demand
const SHOWN_AT_FIRST = 12;
const PLOT_WIDTH = 400;
const PLOT_MIN_WIDTH = 340;
const PLOT_HEIGHT = 250;

// The traces of one series: the reference's under the new run's. Downsampled series show the range of the values
// each point stands for. With smoothing, the values as they are stay behind, faded.
// axis: the plot's horizontal axis, the same for both runs (plot_axis)
export const series_traces = (key, { model_new, model_ref, options, names, colors, axis = plot_axis([model_new, model_ref], key, options.x) }) => {
  const traces = [];
  for (const [side, model] of [['ref', model_ref], ['new', model_new]]) {
    const series = model?.series?.[key];
    const x = x_values(model, key, axis);
    if (!series || !x) continue;
    const color = colors[side];
    const smoothed = options.smoothing > 0;
    if (!smoothed && series.min && series.max) {
      const range = { x, type: 'scatter', mode: 'lines', line: { width: 0 }, hoverinfo: 'skip', showlegend: false, legendgroup: side };
      traces.push({ ...range, y: series.min });
      traces.push({ ...range, y: series.max, fill: 'tonexty', fillcolor: `${color}33` });
    }
    if (smoothed)
      traces.push({ x, y: series.value, type: 'scatter', mode: 'lines', line: { color: `${color}44`, width: 1 }, hoverinfo: 'skip', showlegend: false, legendgroup: side });
    traces.push({
      x,
      y: smooth(series.value, options.smoothing),
      type: 'scatter',
      mode: series.step.length > 1 ? 'lines' : 'markers',
      name: names[side],
      legendgroup: side,
      line: { color, width: 2, dash: side === 'ref' ? 'dash' : undefined },
      marker: { color, size: 6 },
      hovertemplate: `%{y:.5g}<extra>${names[side]}</extra>`,
    });
  }
  return traces;
};

// cursor: where it is on the horizontal axis. onPick(x): clicking a plot moves it, and what the card shows with it:
// - by step, the logged media (media/LoggedMedia.jsx)
// - by time, for the topics of a recording, the recordings (moment.js)
// Plots take the width of their column: as many columns as fit, at least PLOT_MIN_WIDTH wide
const SeriesPlot = ({ name, traces, options, axis, cursor, onPick }) => {
  const [cell, width] = useWidth(PLOT_WIDTH);
  const layout = plot_layout(name, options, { width, height: PLOT_HEIGHT, axis });
  if (cursor !== undefined && cursor !== null)
    layout.shapes = [{ type: 'line', xref: 'x', yref: 'paper', x0: cursor, x1: cursor, y0: 0, y1: 1, line: { color: STEP_CURSOR_COLOR, width: 1.5 } }];
  const onClick = onPick ? event => {
    const x = event?.points?.[0]?.x;
    if (Number.isFinite(x)) onPick(x);
  } : undefined;
  return <div ref={cell} style={{ minWidth: 0 }}><Plot data={traces} layout={layout} config={plot_config} onClick={onClick}/></div>;
};

// The series logged once: their values, one line for all
const shown_value = value => value === null || value === undefined ? 'NaN' : `${Number(value.toPrecision(5))}`;
const LoggedOnce = ({ keys, model_new, model_ref, reference_name }) => <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, margin: '6px 0 0', overflowWrap: 'anywhere' }} data-testid="logged-once">
  Logged once, not plotted:{' '}
  {keys.slice(0, SHOWN_AT_FIRST).map((key, index) => <span key={key}>
    {index > 0 && ', '}{key} <strong>{shown_value(model_new.series[key].value[0])}</strong>
    {model_ref?.series[key]?.value.length > 0 && ` (${reference_name}: ${shown_value(model_ref.series[key].value[0])})`}
  </span>)}
  {keys.length > SHOWN_AT_FIRST && ` and ${keys.length - SHOWN_AT_FIRST} more`}
</p>;

const toolbar_style = { display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap', margin: '6px 0' };
// contain: its width is the card's, not the plots' (they're drawn to the width of their column)
const grid_style = { display: 'grid', gridTemplateColumns: `repeat(auto-fill, minmax(min(${PLOT_MIN_WIDTH}px, 100%), 1fr))`, gap: 4, contain: 'inline-size' };

// - series: the options people chose, the same for all the runs' cards (controls.series in the URL)
// - fallback_to_text: the file was picked by its name (series.json...), without `type: series`: if it isn't a series
//   file, it's shown as text, as before the viewer existed
const SeriesViewer = ({ output_new, output_ref, path, path_ref, labels: labels_, series: chosen, onControlsChange, fallback_to_text, style, media_step, moment, ...props }) => {
  const labels = useLabels(labels_);
  const is_dark = useIsDark();
  const [options, setOptions, preview] = useSeriesOptions(chosen, onControlsChange);
  const [filter, setFilter] = useState('');
  const [show_all, setShowAll] = useState(false);

  const url_new = output_new?.output_dir_url && path ? `${output_new.output_dir_url}/${path}` : undefined;
  const url_ref = url_new && output_ref?.output_dir_url ? `${output_ref.output_dir_url}/${path_ref ?? path}` : undefined;
  const query_new = useQuery({
    ...fileQuery(url_new, { is_running: is_running(output_new), responseType: 'text' }),
    refetchInterval: is_running(output_new) ? REFRESH_INTERVAL : false,
  });
  // without the reference's file, we show the new one alone
  const query_ref = useQuery({
    ...fileQuery(url_ref, { is_running: is_running(output_ref), responseType: 'text' }),
    refetchInterval: is_running(output_ref) ? REFRESH_INTERVAL : false,
  });
  // runs that logged media: the plots show the step their media show, the reference's media steps included, like the
  // section's (media/LoggedMedia.jsx reads the same files)
  const manifests = props.manifests;
  const linkable = !!onControlsChange && path !== SYSTEM_METRICS_FILE && !!manifests?.new;
  const { model: media_new } = useMediaModel(linkable ? output_new : undefined, manifests?.new);
  const media_compared = linkable && !!output_ref && output_ref.id !== output_new?.id && !!manifests?.reference;
  const { model: media_ref } = useMediaModel(media_compared ? output_ref : undefined, manifests?.reference);
  const has_media = linkable && !!media_new;
  const parsed_new = useMemo(() => parse_file(query_new.data), [query_new.data]);
  const parsed_ref = useMemo(() => parse_file(query_ref.isSuccess ? query_ref.data : undefined), [query_ref.isSuccess, query_ref.data]);

  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>;
  if (!url_new || query_new.isPending || (url_ref && query_ref.isPending)) return <ViewerLoading height={style?.height}/>;
  if (parsed_new.error) {
    if (fallback_to_text)
      return <>
        <Callout compact icon="info-sign" style={{ marginBottom: 6 }}>
          Not a series file the viewer reads ({parsed_new.error.message}): shown as text.
        </Callout>
        <Suspense fallback={<ViewerLoading height={style?.height}/>}>
          <LoadableTextViewer {...props} output_new={output_new} output_ref={output_ref} path={path} labels={labels_} style={style}/>
        </Suspense>
      </>;
    return <Callout compact intent="warning" icon="warning-sign">Can't read <code>{path}</code> as series: {parsed_new.error.message}</Callout>;
  }

  const model_new = parsed_new.model;
  const is_other_run = output_ref?.id !== output_new?.id; // a variable: the React Compiler doesn't compile `?.` in a ternary's test
  const model_ref = is_other_run ? parsed_ref.model : null;
  const keys = sorted_keys(Object.keys(model_new.series));
  if (keys.length === 0)
    return <Callout compact icon="info-sign">{is_running(output_new) ? "The run hasn't logged anything yet." : "The run logged no series."}</Callout>;

  // runs that logged media: the plots by step and the media share their step
  const axes = axis_choices([model_new, model_ref]);
  const axis_of = key => plot_axis([model_new, model_ref], key, options.x);
  // what the media show: the step chosen (for all the cards), snapped to the runs' steps, by default the new run's last
  const cursor = media_new?.steps.length ? mediaStepFor(media_new, media_ref, media_step) : media_step;
  const picked = moment_of(moment, { output: output_new, path });
  const needle = filter.trim().toLowerCase();
  const matching = needle ? keys.filter(key => key.toLowerCase().includes(needle)) : keys;
  const curves = matching.filter(key => is_curve(model_new.series[key]) || is_curve(model_ref?.series[key]));
  const singles = matching.filter(key => !curves.includes(key));
  const shown = show_all ? curves : curves.slice(0, SHOWN_AT_FIRST);
  const names = { new: labels?.new ?? 'new', ref: labels?.reference ?? 'reference' };
  const { new: color_new, reference: color_ref } = plot_colors(labels, is_dark);
  const colors = { new: color_new, ref: color_ref };
  const last = Math.max(...keys.map(key => model_new.series[key].time.at(-1) ?? 0));
  const has_ref = !!model_ref && keys.some(key => model_ref.series[key]);

  return <div data-testid="series-viewer">
    <div style={toolbar_style}>
      {is_running(output_new) && <Tag minimal intent="primary" icon="pulse">Live</Tag>}
      <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>
        {keys.length} series{last > 0 && <>, logged over {format_duration(last)}</>}
      </span>
      {has_ref && <span style={{ fontSize: 12 }}>
        <span style={{ color: colors.new, fontWeight: 600 }}>— {names.new}</span>{' '}
        <span style={{ color: colors.ref, fontWeight: 600 }}>- - {names.ref}</span>
      </span>}
      {keys.length > singles.length && <SeriesOptions options={options} setOptions={setOptions} preview={preview} axes={axes}/>}
      {keys.length > 6 && <InputGroup size="small" leftIcon="search" placeholder="Filter series" value={filter} onChange={e => setFilter(e.target.value)} style={{ width: 160 }}/>}
    </div>
    <div style={grid_style}>
      {shown.map(key => {
        const axis = axis_of(key);
        const linked = has_media && axis === 'step';
        // the file says that its values are about a moment (SeriesWriter's by_time_since), not when they were logged
        const timed = axis === 'time' && model_new.series[key].axis === 'time';
        return <SeriesPlot
          key={key}
          name={key}
          options={options}
          axis={axis}
          traces={series_traces(key, { model_new, model_ref, options, names, colors, axis })}
          cursor={linked ? cursor : timed ? picked?.time : undefined}
          onPick={linked ? x => onControlsChange({ media_step: Math.round(x) })
            : timed && onControlsChange ? x => onControlsChange({ moment: moment_at(x, { output: output_new, path, manifest: manifests?.new }) })
            : undefined}
        />;
      })}
    </div>
    {curves.length > shown.length && <Button size="small" variant="minimal" icon="chevron-down" onClick={() => setShowAll(true)}>
      Show the {curves.length - shown.length} other series
    </Button>}
    {singles.length > 0 && <LoggedOnce keys={singles} model_new={model_new} model_ref={model_ref} reference_name={names.ref}/>}
    {needle && matching.length === 0 && <span className={Classes.TEXT_MUTED}>No series matches "{filter}".</span>}
  </div>;
};

export default SeriesViewer;
