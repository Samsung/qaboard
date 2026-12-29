// The Plotly figures of the results compared, once their files are loaded: on the same axes (merge.js), or side by side
// and aligned (align.js). Above them, whose curves are whose, and the switch between the two (choice.js).
//
// Zoom and pan survive redraws (a running run's refresh, the theme, hiding a result...) until the figure changes: its
// uirevision is the files it shows. Side by side, figures zoom together, and so do, unless users unlink them with the
// mode bar's button, the figures of the same file in the other cards (../plotlySync.js). In a card, they also show their
// values at the same place, and hide the same curves.
import { useEffect, useMemo, useRef, useState } from "react";
import { Button, Classes, PopoverNext, SegmentedControl, Tooltip } from "@blueprintjs/core";
import link_icon from "@blueprintjs/icons/lib/esm/generated/16px/paths/link";
import unlink_icon from "@blueprintjs/icons/lib/esm/generated/16px/paths/unlink";
import download_icon from "@blueprintjs/icons/lib/esm/generated/16px/paths/download";

import Plot, { downloadPlot, hoverPlot, relayoutPlotLikeUsers, restylePlotLikeUsers, unhoverPlot } from "../../components/Plot";
import { copyWithToast } from "../../utils/clipboard";
import { usePrefsStore } from "../../stores/prefs";
import { STEP_CURSOR_COLOR } from "../../design/sideColors";
import { createPlotMember } from "../plotlySync";
import { align_figures } from "./align";
import { comparison_plan } from "./compare";
import { ALL_PLOTS, plot_yaml, usePlotChoice } from "./choice";
import { axis_id, axis_key, layout_value, title_text } from "./figure";
import { clicked_frame, frame_axes, mark_frame } from "./frames";
import { same_points } from "./hover";
import { merge_figures } from "./merge";
import styles from "./plotly.module.css";


// A figure that zooms and pans with the others of its group
// axes: { [its axis]: the group's name for it }, for a figure whose subplots are elsewhere
// frames: { axis, frame, onPick }, for the plots by frame of a run with videos (frames.js). axis: qaboard.yaml's frame_axis
const SyncedPlot = ({ group, axes, onDrawn, frames, layout, ...props }) => {
  const by_frame = frames ? frame_axes({ data: props.data, layout }, frames.axis) : null;
  const picks = by_frame?.size > 0 ? {
    onClick: event => {
      const frame = clicked_frame(event, by_frame);
      if (frame !== undefined) frames.onPick(frame);
    },
  } : undefined;
  const [member] = useState(() => createPlotMember({ relayout: relayoutPlotLikeUsers }));
  const graph_div = useRef(null);
  const drawn = (figure, gd) => {
    graph_div.current = gd;
    member.drawn(gd, group, axes);
    onDrawn?.(gd);
  };
  useEffect(() => {
    if (graph_div.current) member.drawn(graph_div.current, group, axes);
    return () => member.detach();
  }, [member, group, axes]);
  return <Plot {...props} {...picks} layout={picks ? mark_frame({ data: props.data, layout }, by_frame, frames.frame, STEP_CURSOR_COLOR) : layout} onInitialized={drawn} onUpdate={drawn} onRelayout={event => member.relayouted(event)}/>;
};

const icon = path => ({ width: 16, height: 16, path: path.join(' ') });
// The mode bar's button that links or unlinks the figures of a file across cards
const link_button = together => ({
  name: 'qaboard-zoom-together',
  title: together
    ? "Zooms with this file's plots in the other cards: click to zoom it on its own"
    : "Zooms on its own: click to zoom it with this file's plots in the other cards",
  icon: icon(together ? link_icon : unlink_icon),
  click: () => usePrefsStore.getState().setPlotsZoomTogether(!together),
});


// How a result's curves are drawn, as in the figure: its line, its markers, its bars. Tables and numbers have none: its color
const DASH_ARRAYS = { dash: '5 3', dot: '2 2.5', dashdot: '6 2.5 2 2.5', longdash: '9 3', longdashdot: '9 2.5 2 2.5' };
const Sample = ({ sample, symbol, number, dash, color = 'currentColor', side_color }) => {
  if (sample === 'none') return <span className={styles.dot} style={{ background: side_color }}/>;
  if (sample === 'line') return <svg width={26} height={10} aria-hidden className={styles.sample}>
    <line x1={0} x2={26} y1={5} y2={5} stroke={color} strokeWidth={2.5} strokeDasharray={DASH_ARRAYS[dash]}/>
  </svg>;
  const common = { stroke: color, strokeWidth: 1.5 };
  return <svg width={12} height={12} aria-hidden className={styles.sample}>
    {sample === 'marker'
      ? <g {...common} fill={number === 0 ? color : 'none'}>
        {symbol === 'diamond' ? <path d="M6 1L11 6L6 11L1 6Z"/> : symbol === 'square' ? <rect x={2} y={2} width={8} height={8}/> : symbol ? <path d="M6 1.5L11 10H1Z"/> : <circle cx={6} cy={6} r={4}/>}
      </g>
      : <>
        <rect
          x={1} y={1} width={10} height={10} {...common}
          fill={number === 0 || sample === 'box' ? color : 'none'} fillOpacity={number === 0 ? 1 : 0.2}
          // drawn next to each other, fainter and fainter
          strokeOpacity={sample === 'box' && number > 1 ? Math.max(0.3, 1.1 - 0.3 * number) : 1}
        />
        {sample === 'bar' && number > 0 && <path d="M1 6L6 1M1 11L11 1M6 11L11 6" {...common} strokeWidth={1.2} transform={number % 2 === 0 ? 'matrix(-1 0 0 1 12 0)' : undefined}/>}
      </>}
  </svg>;
};

const list = names => names.length > 4 ? `${names.slice(0, 3).join(', ')} and ${names.length - 3} more` : names.join(', ');

// What a reference's title says when it isn't the new one's, e.g. "Color error, mean 3.02"
const own_title = (sides, side) => {
  const [title, new_title] = [side, sides[0]].map(({ figure }) => title_text(figure?.layout?.title));
  return title && title !== new_title ? title : '';
};

const Key = ({ sides, merged, hidden, setHidden }) => <div className={styles.key} role="group" aria-label="Results on the plot">
  {sides.map((side, i) => {
    const drawn = merged.sides[i];
    const is_hidden = hidden.has(side.id);
    const is_last = !is_hidden && sides.length - hidden.size === 1;
    const title = own_title(sides, side);
    return <button
      key={side.id}
      type="button"
      className={styles.side}
      aria-pressed={!is_hidden}
      disabled={is_last}
      title={is_last ? undefined : `${is_hidden ? 'Show' : 'Hide'} ${side.label}${title ? `: ${title}` : ''}`}
      onClick={() => setHidden(new Set(is_hidden ? [...hidden].filter(id => id !== side.id) : [...hidden, side.id]))}
    >
      <Sample sample={drawn.sample} symbol={drawn.symbol} number={i} dash={drawn.dash} color={drawn.color} side_color={side.color}/>
      <span>{side.label}</span>
      {title && <span className={styles.title}>{title}</span>}
    </button>;
  })}
</div>;


const view_names = { 'overlay': 'Overlay', 'side-by-side': 'Side by side' };
const in_words = { 'overlay': 'on the same axes', 'side-by-side': 'side by side' };

// People's choice only shows for them: how to make it the project's
const SaveChoice = ({ yaml, view, name, onReset }) => <PopoverNext
  placement="bottom-end"
  content={<div className={styles.save}>
    <p>Only you see {name ? <strong>{name}</strong> : 'this plot'} {in_words[view]}: this browser remembers it. To make it the default for everyone, set
      {' '}<code>side_by_side</code> in <em>qaboard.yaml</em>:</p>
    <pre className={Classes.CODE_BLOCK}>{yaml}</pre>
    <div className={styles.actions}>
      <Button size="small" intent="primary" icon="clipboard" text="Copy for qaboard.yaml" onClick={() => copyWithToast(yaml, { what: 'the visualization' })}/>
      <Button size="small" variant="minimal" icon="reset" text="Back to the default" className={Classes.POPOVER_DISMISS} onClick={onReset}/>
    </div>
  </div>}
>
  <Button size="small" variant="minimal" icon="floppy-disk" text="Save for everyone"/>
</PopoverNext>;

const ViewSwitch = ({ project, plot, name, plan, yaml_of }) => {
  const setPlotView = usePrefsStore(state => state.setPlotView);
  // the choice made for all the plots stays the others'
  const for_all = usePrefsStore(state => state.plotViews?.[project ?? '']?.[ALL_PLOTS]);
  const pick = view => setPlotView(project, plot, view === (for_all ?? plan.by_default) ? undefined : view);
  const why = !plan.can_overlay ? `Side by side: ${plan.reason}.`
    : plan.reason ? `Side by side by default: ${plan.reason}.`
      : `${view_names[plan.by_default]} by default${plan.by_default === 'side-by-side' ? ', from qaboard.yaml' : ''}. Your choice is for all the runs, and remembered.`;
  return <div className={styles.switch}>
    {plan.view !== plan.by_default && <SaveChoice
      yaml={yaml_of(plan.view === 'side-by-side')} view={plan.view} name={name}
      onReset={() => setPlotView(project, plot, for_all && for_all !== plan.by_default ? plan.by_default : undefined)}
    />}
    <Tooltip content={<span className={styles.why}>{why}</span>} placement="top-end" hoverOpenDelay={400}>
      <SegmentedControl
        aria-label="Overlay or side by side"
        size="small"
        options={[{ value: 'overlay', label: view_names.overlay, disabled: !plan.can_overlay }, { value: 'side-by-side', label: view_names['side-by-side'] }]}
        value={plan.view}
        onValueChange={pick}
      />
    </Tooltip>
  </div>;
};


const NO_BUTTONS = [];
const Overlay = ({ sides, layout, width, merged, hidden, revision, config, onError, ...synced }) => {
  // the image says whose the curves are, as the page does above the plot. On white, whatever the theme
  const download = {
    name: 'qaboard-download',
    title: 'Download plot as a PNG',
    icon: icon(download_icon),
    click: gd => {
      const figure = merge_figures(sides, { hidden, layout, standalone: true });
      const shown = gd._fullLayout ?? {};
      for (const key of Object.keys(figure.layout))
        if (/^[xy]axis\d*$/.test(key) && Array.isArray(shown[key]?.range)) figure.layout[key] = { ...figure.layout[key], range: [...shown[key].range], autorange: false };
      return downloadPlot(structuredClone(figure), { filename: title_text(figure.layout.title) || 'plot', width: shown.width, height: shown.height });
    },
  };
  return <SyncedPlot
    data={merged.data}
    // Plotly changes the layouts it's given (e.g. to the ranges users zoom to): each figure gets its own copy, else
    // the cached file would change
    layout={structuredClone({ ...merged.layout, width, uirevision: revision })}
    config={sides.length > 1 ? { ...config, modeBarButtonsToRemove: ['toImage'], modeBarButtonsToAdd: [download, ...(config.modeBarButtonsToAdd ?? NO_BUTTONS)] } : config}
    onError={error => {
      console.error('Could not draw the plots on the same axes', error);
      onError();
    }}
    {...synced}
  />;
};


// The narrowest a figure can be next to others, and the least room for its axes, without its margins
const MIN_WIDTH = 280;
const MIN_PLOT = 150;
const GAP = 8;
const columns_for = (count, width, figures) => {
  const margins = Math.max(...figures.map(({ layout }) => (layout?.margin?.l ?? 80) + (layout?.margin?.r ?? 80)));
  for (let columns = Math.min(count, 4); columns > 1; columns--) {
    const each = (width - GAP * (columns - 1)) / columns;
    if (each >= MIN_WIDTH && each - margins >= Math.min(MIN_PLOT, width - margins)) return columns;
  }
  return 1;
};

// `figures`: [{ side, figure }], the ground truth's curves are in each
const SideBySide = ({ figures, revision_of, width, ...synced }) => {
  const graph_divs = useRef(new Map());
  const following = useRef(false);
  const aligned = useMemo(() => align_figures(figures.map(({ figure }) => figure)), [figures]);
  const columns = columns_for(figures.length, width, aligned);
  const each = Math.floor((width - GAP * (columns - 1)) / columns);
  const others = id => [...graph_divs.current].filter(([key, gd]) => key !== id && gd?.isConnected);
  const aligned_of = id => aligned[figures.findIndex(({ side }) => side.id === id)] ?? {};

  // the values at the pointer, in all the figures: of the same curves, at the same place along x
  const hover = (id, event) => {
    const points = (event.points ?? []).filter(point => point.curveNumber !== undefined && point.pointNumber !== undefined);
    if (points.length === 0) return;
    const { xaxis, yaxis } = points[0].fullData ?? {};
    const { axes: names, curves } = aligned_of(id);
    const [x, y] = [xaxis, yaxis].map(axis => axis && (names?.[axis_key(axis)] ?? axis_key(axis)));
    for (const [key, gd] of others(id)) {
      const { axes: theirs, curves: their_curves } = aligned_of(key);
      const subplot = x && y
        ? [x, y].map(name => axis_id(theirs ? Object.keys(theirs).find(own => theirs[own] === name) ?? '' : name)).join('')
        : points[0].fullData?.subplot;
      if (!subplot || (x && !gd._fullLayout?._plots?.[subplot])) continue;
      const same = same_points(points, curves, gd, their_curves);
      if (same.length > 0) hoverPlot(gd, same, subplot);
      else unhoverPlot(gd);
    }
  };
  const unhover = id => others(id).forEach(([, gd]) => unhoverPlot(gd));

  // a curve hidden from the legend, or shown again: in all the figures
  const restyled = (id, [update, indices] = []) => {
    if (following.current || update?.visible === undefined || !Array.isArray(indices)) return;
    const { curves } = aligned_of(id);
    if (!curves) return;
    const visible = new Map(indices.map((index, i) => [curves[index], [].concat(update.visible)[i % [].concat(update.visible).length]]));
    following.current = true;
    const changes = others(id).map(([key, gd]) => {
      const { curves: matched } = aligned_of(key);
      const targets = gd.data.map((_, i) => i).filter(i => visible.has(matched[i]) && (gd.data[i].visible ?? true) !== visible.get(matched[i]));
      return targets.length > 0 ? restylePlotLikeUsers(gd, { visible: targets.map(i => visible.get(matched[i])) }, targets) : undefined;
    });
    Promise.allSettled(changes).then(() => { following.current = false; });
  };

  return <div className={styles.figures} style={{ gap: GAP }}>
    {figures.map(({ side }, i) => {
      const { data, layout, axes } = aligned[i];
      // next to others, a legend at the right would take the room of the axes
      const legend = columns > 1 && !['x', 'y', 'orientation'].some(key => layout.legend?.[key] !== undefined) && !['x', 'y', 'orientation'].some(key => layout_value(layout, 'legend')?.[key] !== undefined)
        ? { orientation: 'h', yref: 'container', y: 0, yanchor: 'bottom', x: 0, ...layout.legend }
        : layout.legend;
      return <figure key={side.id} className={styles.figure} style={{ width: each }}>
        <figcaption className={styles.caption}><span className={styles.dot} style={{ background: side.color }}/>{side.label}</figcaption>
        <SyncedPlot
          data={data}
          layout={structuredClone({ ...layout, legend, width: each, uirevision: revision_of(side) })}
          axes={axes}
          onDrawn={gd => graph_divs.current.set(side.id, gd)}
          onHover={event => hover(side.id, event)}
          onUnhover={() => unhover(side.id)}
          onRestyle={event => restyled(side.id, event)}
          {...synced}
        />
      </figure>;
    })}
  </div>;
};


const no_hidden = new Set();
// sides: [{ id, label, color, figure, url }], the new run's first, then the references', then the ground truth's
//    (id: 'groundtruth'). `color`: the page's color for the result, in the theme.
// missing: the names of the references without this plot.
// width: the plot's. room: what there is for several next to each other, when nothing says how wide plots are. layout, side_by_side: qaboard.yaml's. plot: what people's choice is about, for all the runs.
// frames: SyncedPlot's.
// yaml_of(side_by_side): what to paste in qaboard.yaml. group: the figures it zooms with.
const PlotComparison = ({ sides, missing, width: one_width, room, fit, layout, side_by_side, project, plot, name, config, path, group, is_dark, together, frames }) => {
  const [hidden_, setHidden] = useState(no_hidden);
  const choice = usePlotChoice(project, plot);
  const background = is_dark ? '#1c2127' : '#ffffff';
  // a result that isn't compared anymore isn't hidden when it comes back
  const hidden = useMemo(() => {
    const ids = sides.filter(side => hidden_.has(side.id)).map(side => side.id);
    return ids.length === 0 || ids.length === sides.length ? no_hidden : new Set(ids);
  }, [hidden_, sides]);
  const results = useMemo(() => sides.filter(side => side.id !== 'groundtruth'), [sides]);
  // Plotly couldn't draw these figures on the same axes: one with something we don't know. Side by side, they're as they were
  const [failed, setFailed] = useState(null);
  const plan = useMemo(() => {
    const planned = comparison_plan(results.map(side => side.figure), { side_by_side, choice });
    return failed === results && results.length > 1
      ? { view: 'side-by-side', by_default: 'side-by-side', can_overlay: false, reason: "Plotly couldn't draw these figures on the same axes" }
      : planned;
  }, [results, side_by_side, choice, failed]);
  const is_overlay = plan.view === 'overlay';
  // each as wide as when there are two
  const width = is_overlay || !room ? one_width : Math.max(one_width, Math.min(room, results.length * one_width / 2));
  const merged = useMemo(() => is_overlay ? merge_figures(sides, { hidden, background, layout }) : null, [is_overlay, sides, hidden, background, layout]);
  const figures = useMemo(() => {
    if (is_overlay) return null;
    const groundtruth = sides.find(side => side.id === 'groundtruth');
    return results.map(side => ({
      side,
      figure: merge_figures(groundtruth ? [side, groundtruth] : [side], { background, layout, alone: true }),
    }));
  }, [is_overlay, sides, results, background, layout]);

  const plot_config = useMemo(() => ({ modeBarButtonsToAdd: [link_button(together)] }), [together]);
  const synced = { group, frames, config: plot_config, revision: together ? 'together' : 'own' };

  if (merged && merged.data.length === 0 && sides.length === 1) return null;
  const same = merged ? sides.slice(1).filter(side => !hidden.has(side.id)).map(side => ({ side, names: merged.sides.find(s => s.id === side.id).same })).filter(({ names }) => names.length > 0) : [];
  const notes = [
    ...same.map(({ side, names }) => `Same as ${side.label}: ${names.some(n => !n) ? 'the curve' : list(names)}.`),
    ...(merged?.not_shared.length > 0 && sides.length > 1 ? [`The ${list(merged.not_shared)} are only ${sides[0].label}'s: see the others side by side.`] : []),
    ...(merged?.missing.length > 0 ? [`Not on these axes: ${list([...new Set(merged.missing.map(m => m.name))])}, see it side by side.`] : []),
    ...(missing?.length > 0 ? [`No such plot for ${list(missing)}.`] : []),
  ];
  const goes_to_frames = !!frames && (merged ? [merged] : figures.map(({ figure }) => figure)).some(figure => frame_axes(figure, frames.axis).size > 0);
  if (goes_to_frames) notes.push('Click a point to show its frame in the video.');
  return <div className={styles.comparison}>
    {sides.length > 1 && <div className={styles.toolbar} style={{ maxWidth: width }}>
      {is_overlay ? <Key sides={sides} merged={merged} hidden={hidden} setHidden={setHidden}/> : <span/>}
      {results.length > 1 && <ViewSwitch
        project={project} plot={plot} name={name} plan={plan}
        yaml_of={is_side_by_side => plot_yaml({ config, name, path, side_by_side: is_side_by_side })}
      />}
    </div>}
    {is_overlay
      ? <Overlay sides={sides} layout={layout} width={fit(merged.layout.width ?? width)} merged={merged} hidden={hidden} onError={() => setFailed(results)} revision={sides.map(side => side.url).join(' ')} {...synced}/>
      : <SideBySide figures={figures} width={width} revision_of={side => side.url} {...synced}/>}
    {notes.length > 0 && <div className={styles.notes}>{notes.join(' ')}</div>}
  </div>;
};

export default PlotComparison;
