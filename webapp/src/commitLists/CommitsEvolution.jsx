import { Fragment, useEffect, useMemo, useRef, useState } from "react";

import styled from "styled-components";

import Plot from "../components/Plot";
import {
  Button,
  Classes,
  HTMLSelect,
  Icon,
  Tag,
  Tooltip,
  Colors,
  FormGroup,
  Switch
} from "@blueprintjs/core";

import { useSelected, updateSelected } from "../routing/selection";
import { useSiteConfig } from "../hooks/server";
import { useUrlText } from "../hooks/useUrlText";
import { OutputCard } from "../viewers/OutputCard";
import { useViewerControls, config_visualizations } from "../viewers/controls";
import { BitAccuracyForm, bit_accuracy_url_defaults } from "../viewers/bit_accuracy/utils";
import { hash_color } from "../utils/colors";
import { average, median } from "../utils/numbers";
import { metric_info } from "../metrics/metricDefinitions";
import { make_output_filter } from "../utils/runFilters";
import { aggregation_name, geomean, summary_aggregation } from "../utils/compare";
import { matching_output } from "../matching/match";
import { yAxisSuffix, hasAllMetrics, sum, commitsInOrder, commitTicks, commitHoverText, testName, rangeWithoutEarlyOutliers, targetFits } from "./evolutionAxis";
import { full_date } from "../trends/dates";
import { Link } from "../routing/router";
import { list_metric_keys } from "../metrics/keyMetrics";
import { Callout } from "../components/headings";
import { NonIdealState } from "../components/states";


// As wide as its container
let default_layout = {
  margin: {
    // will eat into the drawing area
    l: 40,
    r: 30,
    b: 40,
    t: 0,
    pad: 0
  },
  autosize: true,
  yaxis: {
    showgrid: false,
    showline: false,
    // the margin grows to fit the tick labels: the top one has the unit, e.g. "1000 ms"
    automargin: true,
  },
  hovermode: "closest",
  hoverinfo: "y",
  hoverlabel: {
    namelength: -1
  },
  legend: {
    "y": 0.01,
  },
};




const color_line = { default: Colors.BLUE3 };
const color_marker = { default: Colors.BLUE2 };

// x: the commit's position (commitsInOrder), customdata: its date, text: what hovering says of it
const commit_points = (commits, position) => ({
  x: commits.map(c => position.get(c.id)),
  customdata: commits.map(c => c.authored_datetime),
  text: commits.map(commitHoverText),
});
const hovertemplate = suffix => `<b>%{y:.4~g}${suffix}</b><br>%{text}<extra>%{fullData.name}</extra>`;

// One trace per batch: a metric aggregated over all the outputs
const traces_per_batch = ({ commits, position, metrics, aggregation, available_metrics, per_output_granularity, output_filter, shown_batches }) => {
  let shown_aggregation = aggregation || "average";
  let traces = [];
  let traces_metadata = [];
  const output_filter_ = per_output_granularity ? make_output_filter(output_filter) : null;
  metrics.forEach(key => {
    const metric = metric_info(available_metrics, key);
    shown_batches.forEach(label => {
      const commits_with_batch = per_output_granularity
        ? commits.filter(c => !!c.batches[label])
        : commits.filter(c => hasAllMetrics(c, label, metrics, shown_aggregation));
      if (commits_with_batch.length === 0) return;
      let y;
      if (!per_output_granularity) {
        y = commits_with_batch.map(c => c.batches[label].aggregated_metrics[`${metric.key}_${shown_aggregation}`])
      } else {
        let aggregation_func = { median, average, sum, geomean }[shown_aggregation] || average;
        y = commits_with_batch
              .map(c => Object.values(c.batches[label].outputs || {}).filter(output_filter_))
              .map(outputs => aggregation_func(outputs.map(o => o.metrics[metric.key])))
      }
      // remove NaN
      y = y.map(x => (x === undefined || x === null || isNaN(x)) ? null : x * metric.scale)
      traces.push({
        name: `${label} ${metrics.length > 1 ? metric.label : ""}`.trim(),
        type: "scatter",
        mode: "lines+markers",
        ...commit_points(commits_with_batch, position),
        y,
        hovertemplate: hovertemplate(metric.suffix ?? ''),
        marker: { size: 10, color: color_marker[label] },
        line: { width: 2, color: color_line[label] },
      });
      traces_metadata.push({ label, commits: commits_with_batch });
    });
  });
  return { traces, traces_metadata };
}

// One trace per test (input+configuration)
const traces_per_test = ({ commits, position, metrics, available_metrics, output_filter, relative, shown_batches }) => {
  const output_filter_ = make_output_filter(output_filter);
  let traces = [];
  let traces_metadata = [];
  metrics.forEach(key => {
    const metric = metric_info(available_metrics, key);
    shown_batches.forEach(label => {
      const commits_with_batch = commits.filter(c => !!c.batches[label]);
      // test => commit => first matching output, computed in one pass
      const by_test = new Map();
      commits_with_batch.forEach(c => {
        Object.values(c.batches[label].outputs || {})
          .filter(output_filter_)
          .forEach(o => {
            const test = JSON.stringify([o.test_input_path, o.configurations]);
            if (!by_test.has(test)) by_test.set(test, new Map());
            const outputs = by_test.get(test);
            if (!outputs.has(c)) outputs.set(c, o);
          });
      });
      by_test.forEach((outputs, test) => {
        const [test_input_path, configurations] = JSON.parse(test);
        const valid = m => !(isNaN(m) || m === null || m === undefined);
        const commits_with_output = commits_with_batch.filter(c => outputs.has(c) && valid(outputs.get(c).metrics[metric.key]));
        const values = commits_with_output.map(c => outputs.get(c).metrics[metric.key] * metric.scale);
        const y0 = values[values.length - 1];
        const y = (relative && !!y0) ? values.map(v => 100 * v / y0) : values;
        // each test its color: a test's configurations are different tests
        const color = hash_color(test);
        const name = `${testName(test_input_path, configurations)}${shown_batches.length > 1 ? ` · ${label}` : ''}`;
        traces.push({
          name,
          type: "scatter",
          mode: "lines+markers",
          ...commit_points(commits_with_output, position),
          y,
          hovertemplate: hovertemplate(relative ? '' : (metric.suffix ?? '')),
          marker: { size: 7, color, opacity: 0.95 },
          line: { width: 3, color, dash: label === "default" ? "solid" : "dot" },
          legendgroup: test_input_path,
          showlegend: false,
          connectgaps: true,
        });
        traces_metadata.push({ key: `${label}|${test}`, name, color, test_input_path, configurations, label, commits: commits_with_output, last: y[0] });
      });
    });
  });
  return { traces, traces_metadata };
}


const commit_line = (x, color) => ({
  type: "line",
  layer: "below",
  xref: "x",
  x0: x,
  x1: x,
  yref: "paper",
  y0: 0,
  y1: 1,
  line: { color, width: 3, dash: "dashdot" },
});
// the dashed lines of the commit previewed and the one it's compared with, and their dots below the chart
const NEW_LINE = "rgba(217, 130, 43, 0.6)";
const REF_LINE = "rgba(19, 124, 189, 0.6)";

// The target's line, null without one. It's each run's: it means nothing for a sum over the runs, nor for the tests'
// lines when they are relative to their first commit (`relative` changes only those: they have no `aggregation`)
const target_line = ({ metric, aggregation, relative }) => {
  // 0 is a target, e.g. of failed tests
  const target = typeof metric.target === 'number' ? metric.target * metric.scale : NaN;
  return !(relative && !aggregation) && Number.isFinite(target) && aggregation !== 'sum' ? target : null;
};

// threshold: where to draw the target's line, null: nowhere
const make_layout = ({ metric = {}, aggregation, relative, threshold, sorted, position, shown_commit, shown_commit_ref, y_range }) => {
  const shapes = [];
  if (threshold !== null)
    shapes.push({
      type: "line",
      layer: "below",
      xref: "paper",
      x0: 0,
      x1: 1,
      yref: "y",
      y0: threshold,
      y1: threshold,
      line: { color: "rgba(150, 150, 150, 0.5)", width: 3, dash: "dashdot" },
    })
  // a commit compared with itself: the others are compared with it, it's the reference
  if (position.has(shown_commit?.id))
    shapes.push(commit_line(position.get(shown_commit.id), shown_commit_ref?.id === shown_commit.id ? REF_LINE : NEW_LINE))
  if (position.has(shown_commit_ref?.id) && shown_commit_ref.id !== shown_commit?.id)
    shapes.push(commit_line(position.get(shown_commit_ref.id), REF_LINE))
  const { tickvals, ticktext } = commitTicks(sorted);
  return {
    ...default_layout,
    // plotly keeps the user's zoom and pan while the uirevision doesn't change
    uirevision: `evolution ${y_range ? 'zoomed' : ''}`,
    height: !!aggregation ? 180 : 250,
    xaxis: {
      // commit after commit, oldest on the left
      tickmode: 'array',
      tickvals,
      ticktext,
      range: [-0.5, Math.max(sorted.length - 0.5, 0.5)],
      showgrid: false,
      zeroline: false,
    },
    yaxis: {
      ...default_layout.yaxis,
      // only the tests' lines are relative
      ticksuffix: yAxisSuffix(metric, relative && !aggregation),
      showticksuffix: 'last',
      type: metric.plot_scale || 'linear',
      ...(y_range ? { range: y_range } : {}),
    },
    shapes,
  };
}

// The commit page of a commit, compared with another
const commit_link = (project, commit, ref, label) => {
  const search = new URLSearchParams();
  if (label && label !== 'default') { search.set('batch', label); search.set('batch_ref', label); }
  if (ref && ref.id !== commit.id) search.set('reference', ref.id);
  const query = search.toString();
  return `/${project}/commit/${commit.id}${query ? `?${query}` : ''}`;
};

const Evolution = styled.div`
  .qa-evolution-legend {
    list-style: none;
    margin: 4px 0 0;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 2px 16px;
    font-size: 12px;
    max-height: 160px;
    overflow-y: auto;
  }
  .qa-evolution-legend li { cursor: default; }
  .qa-evolution-outliers {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 0 4px;
    min-height: 24px;
    margin-bottom: 4px;
    font-size: 12px;
  }
  .qa-evolution-outliers button { font-size: inherit; }
  .qa-evolution-preview {
    margin-top: 16px;
    padding-top: 12px;
    border-top: 1px solid var(--qa-border);
  }
  .qa-evolution-preview-head {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-start;
    gap: 8px 16px;
    margin-bottom: 10px;
  }
  .qa-evolution-preview-commits {
    flex: 1 1 400px;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .qa-evolution-preview-commits > div { display: flex; align-items: baseline; }
  .qa-evolution-preview-actions {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }
`;

const Dot = ({ color }) => <span aria-hidden style={{ display: 'inline-block', width: 10, height: 10, borderRadius: 5, background: color, marginRight: 6, flex: 'none' }}/>;
const CommitName = ({ commit }) => <span style={{ minWidth: 0 }}>
  <code>{commit.id.slice(0, 7)}</code>{" "}
  <span>{(commit.message ?? '').split('\n')[0]}</span>{" "}
  <span className={Classes.TEXT_MUTED}>{full_date(commit.authored_datetime)}</span>
</span>;

// The tests' lines, named: the first ones (the highest at the latest commit), then "N more". Hovering one highlights
// its line; the test of the point hovered last is in bold.
const LEGEND_SHOWN = 8;
const TestsLegend = ({ items, highlighted, previewed, onHighlight }) => {
  const [expanded, setExpanded] = useState(false);
  if (items.length < 2) return null;
  const shown = expanded ? items : items.slice(0, LEGEND_SHOWN);
  const more = items.length - shown.length;
  // oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- hovering only highlights a line
  return <ul className="qa-evolution-legend" aria-label="Tests" onMouseLeave={() => onHighlight(null)}>
    {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions -- hovering only highlights a line */}
    {shown.map(item => <li
      key={item.key}
      onMouseEnter={() => onHighlight(item.key)}
      style={{ opacity: highlighted && highlighted !== item.key ? 0.45 : 1, fontWeight: previewed === item.key ? 600 : undefined }}
    >
      <span aria-hidden style={{ display: 'inline-block', width: 14, height: 3, borderRadius: 2, background: item.color, marginRight: 6, verticalAlign: 'middle' }}/>
      {item.name}
    </li>)}
    {more > 0 && <li><Button variant="minimal" size="small" onClick={() => setExpanded(true)} text={`${more.toLocaleString('en')} more`}/></li>}
    {expanded && items.length > LEGEND_SHOWN && <li><Button variant="minimal" size="small" onClick={() => setExpanded(false)} text="Fewer"/></li>}
  </ul>;
};


// Says which commits are out of the chart (rangeWithoutEarlyOutliers), and shows them
const OutliersNote = ({ range, left_out: { commits, value }, unit, shown, onToggle }) => {
  const above = value > range[1];
  const text = `${Number(value.toPrecision(4)).toLocaleString('en')}${unit}`;
  return <div className={`qa-evolution-outliers ${Classes.TEXT_MUTED}`}>
    {!shown && <span>
      <Icon icon={above ? 'arrow-up' : 'arrow-down'} size={12} style={{ marginRight: 6 }}/>
      {commits === 1 ? 'One of the first commits is' : `${commits} of the first commits are`} off the chart, {commits === 1 ? 'at' : above ? 'up to' : 'down to'} {text}
    </span>}
    <Button variant="minimal" size="small" intent="primary" onClick={onToggle} text={shown ? 'Zoom on the others' : commits === 1 ? 'Show it' : 'Show them'}/>
  </div>;
};

const CommitsEvolutionPerTest = props => {
  const {
    project,
    project_data,
    commits,
    new_commit,
    ref_commit,
    shown_batches,
    metrics,
    output_filter = '',
    aggregation,
    per_output_granularity,
    relative,
    show_bit_accuracy,
    available_metrics = {},
    onSelect,
  } = props;
  const qatools_config = project_data?.data?.qatools_config;

  // the point hovered last: its test, its commit and the one it's compared with (null: none)
  const [preview, setPreview] = useState(null);
  // after a click, the others are compared with that commit
  const [frozen, setFrozen] = useState(null);
  // the test whose line stands out
  const [highlighted, setHighlighted] = useState(null);

  // controls of the output viewers
  const [controls, updateControls] = useViewerControls(qatools_config);

  const { sorted, position } = useMemo(() => commitsInOrder(commits), [commits]);
  const { traces, traces_metadata } = useMemo(() => {
    const params = { commits, position, metrics, aggregation, available_metrics, per_output_granularity, output_filter, relative, shown_batches };
    return !!aggregation ? traces_per_batch(params) : traces_per_test(params);
  }, [commits, position, metrics, aggregation, available_metrics, per_output_granularity, output_filter, relative, shown_batches]);
  // the tests' lines from the highest at their latest commit
  const legend_items = useMemo(
    () => aggregation ? [] : [...traces_metadata].sort((a, b) => (b.last ?? -Infinity) - (a.last ?? -Infinity)),
    [aggregation, traces_metadata],
  );
  const shown_traces = useMemo(() => !highlighted ? traces : traces.map((trace, i) => traces_metadata[i].key === highlighted
    ? { ...trace, line: { ...trace.line, width: 4 } }
    : { ...trace, opacity: 0.2 }), [traces, traces_metadata, highlighted]);

  const shown_commit = preview?.commit ?? new_commit;
  const shown_commit_ref = preview ? preview.ref : ref_commit;
  const metric = useMemo(() => metrics[0] ? metric_info(available_metrics, metrics[0]) : undefined, [available_metrics, metrics]);
  // the first commits' extreme values would flatten the others: they're out of the chart until people ask for them
  const [show_outliers, setShowOutliers] = useState(false);
  const { readable, target, target_fits } = useMemo(() => {
    if (!metric) return { readable: null, target: null };
    const series = traces.map(trace => trace.x.map((x, i) => [x, trace.y[i]]));
    const is_log = (metric.plot_scale || 'linear') !== 'linear';
    const target = target_line({ metric, aggregation, relative });
    const without_target = is_log ? null : rangeWithoutEarlyOutliers(series);
    const target_fits = target !== null && targetFits(series, target, { range: show_outliers ? undefined : without_target?.range, is_log });
    return { target, target_fits, readable: target_fits && without_target && !show_outliers ? rangeWithoutEarlyOutliers(series, [target]) : without_target };
  }, [traces, metric, aggregation, relative, show_outliers]);
  const y_range = show_outliers ? undefined : readable?.range;
  const threshold = target_fits ? target : null;
  const layout = useMemo(
    () => make_layout({ metric, aggregation, relative, threshold, sorted, position, shown_commit, shown_commit_ref, y_range }),
    [metric, aggregation, relative, threshold, sorted, position, shown_commit, shown_commit_ref, y_range],
  );

  // the commits of a line, latest first
  const point_of = e => {
    const { pointNumber: point_number, curveNumber: curve_number } = e.points[0];
    const meta = traces_metadata[curve_number];
    const commit = meta.commits[point_number];
    const before = meta.commits.filter(c => position.get(c.id) < position.get(commit.id));
    const previous = before.reduce((latest, c) => (!latest || position.get(c.id) > position.get(latest.id)) ? c : latest, null);
    return { meta, commit, previous };
  };

  // Moving over the plot hovers many points: the page shows the commits once the pointer pauses on one
  const select_timer = useRef(null);
  useEffect(() => () => clearTimeout(select_timer.current), []);
  const onHover = e => {
    const { meta, commit, previous } = point_of(e);
    const ref = frozen ?? previous;
    // Plotly hovers the point again when it draws the chart again
    if (preview && preview.commit.id === commit.id && preview.key === meta.key && preview.ref?.id === ref?.id) return;
    clearTimeout(select_timer.current);
    select_timer.current = setTimeout(() => onSelect?.({ new_commit_id: commit.id, ...(ref ? { ref_commit_id: ref.id } : {}) }), 150);
    setPreview({ ...meta, commit, ref });
  };
  const onClick = e => {
    const { meta, commit } = point_of(e);
    clearTimeout(select_timer.current);
    onSelect?.({ ref_commit_id: commit.id, new_commit_id: commit.id });
    setFrozen(commit);
    setPreview({ ...meta, commit, ref: commit });
  };
  const unfreeze = () => {
    setFrozen(null);
    setPreview(null);
  };

  const toggle = name => () => updateControls({ ...controls, [name]: !controls[name] });
  const toggle_show = name => () => updateControls({ ...controls, show: { ...controls.show, [name]: !controls.show[name] } });

  // the hovered test's run in the hovered commit, and in the commit it's compared with
  const { hovered_output, output_ref, mismatch } = useMemo(() => {
    if (!preview?.test_input_path) return {};
    const configurations_str = JSON.stringify(preview.configurations);
    const output_filter_ = make_output_filter(output_filter);
    const hovered_output = Object.values(preview.commit.batches[preview.label]?.outputs || {})
      .find(o => o.test_input_path === preview.test_input_path && o.configurations_str === configurations_str && output_filter_(o));
    const ref_batch = preview.ref && preview.ref.id !== preview.commit.id ? preview.ref.batches[preview.label] : undefined;
    const { output_ref, mismatch } = (hovered_output && ref_batch)
      ? matching_output({ output: hovered_output, batch: ref_batch })
      : { output_ref: undefined, mismatch: null };
    return { hovered_output, output_ref, mismatch };
  }, [preview, output_filter]);

  // e.g. when the metric is new, or the filter matches no runs
  const has_data = traces.some(t => t.y.some(v => v !== null));
  if (!has_data) {
    // pages say already when there are no commits
    if (commits.length === 0) return null;
    const metric_label = available_metrics[metrics[0]]?.label ?? metrics[0];
    // the server aggregates a limited number of metrics per list (max_aggregated_metrics, models/Batch.py)
    const left_out = !!aggregation && !per_output_granularity
      && commits.some(c => shown_batches.some(label => c.batches?.[label]?.metrics_not_aggregated?.includes(metrics[0])));
    if (left_out)
      return <NonIdealState
        icon="timeline-line-chart"
        title="Nothing to plot"
        description={<span>
          QA-Board only sums up the project's first metrics here, and <strong>{metric_label}</strong> comes after them.
          {" "}To see it, move it up in the project's main metrics.
        </span>}
      />;
    return <NonIdealState
      icon="timeline-line-chart"
      title="Nothing to plot"
      description={<span>
        No commit in this range has <strong>{metric_label}</strong> for {shown_batches.length > 1 ? 'these batches' : 'this batch'}
        {output_filter.length > 0 && <> and runs that match the filter</>}.
        {" "}Try another metric or a longer date range.
      </span>}
    />;
  }

  const what = show_bit_accuracy ? 'output files' : 'visualizations';
  let panel;
  if (!preview) {
    panel = <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>
      <Icon icon="hand-up" size={12} style={{ marginRight: 6 }}/>
      {!!aggregation
        ? <>Each point is a commit: the {aggregation_name(aggregation)} over its runs, which may not be the same tests in every commit. Hover a point to see its commit.</>
        : <>Hover a point to see that test's {what} at its commit next to the commit before. Click a point to compare the other commits with it.</>}
    </p>;
  } else {
    const { commit, ref } = preview;
    const same = !!ref && ref.id === commit.id;
    const controls_extra = qatools_config?.outputs?.controls || [];
    const visualizations = config_visualizations(qatools_config?.outputs);
    const controls_switches = <>
      {!show_bit_accuracy && visualizations.map((view, idx) => {
        if (!view.default_hidden || controls.show?.[view.name] === undefined || controls.show?.[view.name] === null)
          return <Fragment key={idx}></Fragment>
        return <Switch style={{marginRight: "8px"}} key={idx} checked={controls.show[view.name]} onChange={toggle_show(view.name)} label={view.label || view.name || view.path}/>
      })}
      {controls_extra.map(control => <Switch style={{marginRight: "8px"}} key={control.name} checked={controls[control.name]} onChange={toggle(control.name)} label={control.label || control.name}/>)}
    </>;
    panel = <>
      <div className="qa-evolution-preview-head">
        {preview.name && <Tag minimal style={{ marginRight: 4 }}><Dot color={preview.color}/>{preview.name}</Tag>}
        <div className="qa-evolution-preview-commits">
          <div><Dot color={same ? REF_LINE : NEW_LINE}/><CommitName commit={commit}/></div>
          {same
            ? <div className={Classes.TEXT_MUTED}>The other commits are compared with this one: hover their points.</div>
            : ref
              ? <div><Dot color={REF_LINE}/><span className={Classes.TEXT_MUTED} style={{ marginRight: 6 }}>compared with</span><CommitName commit={ref}/></div>
              : <div className={Classes.TEXT_MUTED}>The first commit shown: nothing before it to compare with.</div>}
        </div>
        <div className="qa-evolution-preview-actions">
          {frozen && <Button variant="outlined" size="small" icon="unlock" onClick={unfreeze} text={`Stop comparing with ${frozen.id.slice(0, 7)}`}/>}
          <Link to={commit_link(project, commit, ref, preview.label)}>
            {ref && !same ? `Open this commit (compared with ${ref.id.slice(0, 7)})` : 'Open this commit'} <Icon icon="arrow-right" size={12}/>
          </Link>
        </div>
      </div>
      {!aggregation && !!hovered_output && !same && <>
        <div style={{display: 'flex', flex: '0 0 auto'}}>{controls_switches}</div>
        <div style={{ maxWidth: 1180 }}>
          <OutputCard
            project={project}
            config={qatools_config}
            metrics={project_data.data?.qatools_metrics}
            commit={commit}
            output_new={hovered_output}
            output_ref={output_ref?.id ? output_ref : undefined}
            mismatch={mismatch}
            style={{ width: '100%', height: '300px' }}
            no_header={true}
            type={show_bit_accuracy ? 'bit_accuracy' : undefined}
            show_all_files={props.show_all_files}
            expand_all={props.expand_all}
            collapse_runs={props.collapse_runs}
            files_filter={props.files_filter}
            controls={controls}
            onControlsChange={changes => updateControls(controls => ({ ...controls, ...changes }))}
          />
        </div>
      </>}
    </>;
  }

  return (
    <Evolution>
      {readable && <OutliersNote
        {...readable}
        unit={yAxisSuffix(metric, relative && !aggregation)}
        shown={show_outliers}
        onToggle={() => setShowOutliers(!show_outliers)}
      />}
      {target !== null && !target_fits && <div className={`qa-evolution-outliers ${Classes.TEXT_MUTED}`}>
        The target, {Number(target.toPrecision(4)).toLocaleString('en')}{metric.suffix ?? ''}, is off the chart
      </div>}
      <Plot
        data={shown_traces}
        layout={layout}
        useResizeHandler
        style={{ width: '100%' }}
        onHover={onHover}
        onClick={onClick}
        onDoubleClick={() => setFrozen(null)}
      />
      <TestsLegend items={legend_items} highlighted={highlighted} previewed={preview?.key} onHighlight={setHighlighted}/>
      <div className="qa-evolution-preview">{panel}</div>
    </Evolution>
  );
}


// The plot's options are kept in the URL
const CommitsEvolution = ({ project, project_data, commits = [], new_commit, ref_commit, style, default_breakdown_per_test, output_filter, per_output_granularity, shown_batches, select_metrics, onSelect }) => {
  const { query } = useSelected();
  const { docs_root } = useSiteConfig();
  const qatools_metrics = project_data?.data?.qatools_metrics;
  const { available_metrics = {}, default_metric: configured_default_metric } = qatools_metrics || {};
  // select_metrics: the Trends page's. Else those lists of commits ask the server to aggregate (aggregation_metrics in commitLists/commitsList.js)
  const offered_metrics = useMemo(
    () => select_metrics?.length > 0 ? select_metrics : list_metric_keys(qatools_metrics),
    [select_metrics, qatools_metrics],
  );
  const default_metric = configured_default_metric || offered_metrics[0];
  const flag = (name, default_value) => query[name] !== undefined ? query[name] === 'true' : default_value;

  const selected_metric = query.selected_metric || default_metric;
  // counts add up over a commit's runs: their definition says so (`aggregation`)
  const default_aggregation = summary_aggregation(available_metrics[selected_metric]);
  const selected_aggregation = query.selected_aggregation || default_aggregation;
  const breakdown_per_test = flag('breakdown_per_test', !!default_breakdown_per_test);
  const relative = flag('relative', default_breakdown_per_test !== true);
  const show_bit_accuracy = flag('show_bit_accuracy', false);
  const metrics = useMemo(() => !!selected_metric ? [selected_metric] : [], [selected_metric]);
  const batches = useMemo(
    () => shown_batches || Object.keys(commits[0]?.batches || {}),
    [shown_batches, commits],
  );

  // Changing the plot's options doesn't add browser history entries, and default values are not in the URL
  const url_defaults = {
    ...bit_accuracy_url_defaults,
    selected_metric: default_metric,
    selected_aggregation: default_aggregation,
    breakdown_per_test: !!default_breakdown_per_test,
    relative: default_breakdown_per_test !== true,
    show_bit_accuracy: false,
  };
  const save = (name, value) => updateSelected({ [name]: value }, { replace: true, defaults: url_defaults });
  const update = name => e => save(name, (e?.target && e.target.value !== undefined) ? e.target.value : e);
  const [files_filter, onFilesFilterChange] = useUrlText(query.files_filter || '', update('files_filter'));
  const toggle = name => () => {
    const values = { breakdown_per_test, relative, show_bit_accuracy };
    save(name, !(values[name] ?? query[name] === 'true'));
  };

  if (!default_metric)
    return <Callout icon="timeline-line-chart" title="No metrics to plot">
      To see metrics over time, return them from your <code>run()</code> function, and say which way is better with <code>Metric()</code>.{" "}
      <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/computing-quantitative-metrics#declaring-metrics`}>Learn more</a>
    </Callout>;

  const offer_breakdown_per_test = default_breakdown_per_test !== undefined && default_breakdown_per_test !== null;
  return (
    <div style={style}>
      <FormGroup inline>
        <HTMLSelect
          id="select-metric"
          aria-label="Metric"
          value={selected_metric}
          onChange={update("selected_metric")}
          minimal
        >
          {/* a link can name another metric: the plot shows it, under its name */}
          {(offered_metrics.includes(selected_metric) ? offered_metrics : [selected_metric, ...offered_metrics]).map(m => (
            <option key={m} value={m}>
              {available_metrics[m]?.label ?? m}
            </option>
          ))}
        </HTMLSelect>
        {!breakdown_per_test && (
          <HTMLSelect
            id="select-aggregation"
            aria-label="Aggregation over the tests"
            value={selected_aggregation}
            onChange={update("selected_aggregation")}
            minimal
          >
            <option key="average" value="average">average</option>
            <option key="median" value="median">median</option>
            <option key="geomean" value="geomean">geometric mean</option>
            <option key="sum" value="sum">sum</option>
          </HTMLSelect>
        )}
        {offer_breakdown_per_test && (
          <Switch
            inline
            label="Breakdown per test"
            checked={breakdown_per_test}
            onChange={toggle("breakdown_per_test")}
          />
        )}
        {offer_breakdown_per_test && breakdown_per_test && (
          <Fragment>
            <Switch
              inline
              labelElement={<Tooltip content="Each test's values as a % of its value at the oldest commit shown">
                <span>Relative to start (@100)</span>
              </Tooltip>}
              checked={relative}
              onChange={toggle("relative")}
            />
            <Switch
              inline
              label="Show output files"
              checked={show_bit_accuracy}
              onChange={toggle("show_bit_accuracy")}
            />
          </Fragment>
        )}
      </FormGroup>
      <CommitsEvolutionPerTest
        project={project}
        project_data={project_data}
        commits={commits}
        new_commit={new_commit}
        ref_commit={ref_commit}
        shown_batches={batches}
        metrics={metrics}
        output_filter={output_filter}
        aggregation={breakdown_per_test ? null : selected_aggregation}
        per_output_granularity={per_output_granularity}
        relative={relative}
        show_bit_accuracy={show_bit_accuracy}
        available_metrics={available_metrics}
        show_all_files={query.show_all_files === 'true'}
        expand_all={query.expand_all === 'true'}
        collapse_runs={query.collapse_runs === 'true'}
        files_filter={query.files_filter || ''}
        onSelect={onSelect}
      />
      {show_bit_accuracy && <BitAccuracyForm
        show_all_files={query.show_all_files === 'true'}
        hide_runs_without_files={query.hide_runs_without_files === 'true'}
        expand_all={query.expand_all === 'true'}
        collapse_runs={query.collapse_runs === 'true'}
        files_filter={files_filter}
        toggle={name => () => save(name, query[name] !== 'true')}
        update={name => name === 'files_filter' ? onFilesFilterChange : update(name)}
      />}
    </div>
  );
}

export default CommitsEvolution;
