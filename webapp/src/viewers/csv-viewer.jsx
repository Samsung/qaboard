// The CSV viewer in QA-Board. A file is shown as what it is: curves for signals over time, on the same axes as the
// references' (plotly/), or a table whose rows are matched with the reference's (csv/CsvTable.jsx, AG Grid). The text
// is always a click away. csv/ reads, plans and compares; this loads the files, and keeps what people chose.
//
// The options in qaboard.yaml: x, columns, key (it comes as row_key: React keeps `key`), tolerance, layout, Plotly's, and frame_axis (plotly/frames.js).
import { useDeferredValue, useEffect, useMemo, useState } from "react";
import { queryOptions, useQueries, useQuery } from "@tanstack/react-query";
import { Button, Classes, HTMLSelect, InputGroup, SegmentedControl, Tag } from "@blueprintjs/core";

import { http } from "../api/http";
import { fileQuery } from "../api/queries";
import { is_running } from "../runs/runStatus";
import { usePrefsStore } from "../stores/prefs";
import { plot_color } from "../design/sideColors";
import { useIsDark } from "../design/theme";
import { useLabels } from "../comparison/useComparison";
import { loadable } from "../utils/loadable";
import { humanFileSize } from "./bit_accuracy/utils";
import { run_file_url } from "../utils/paths";
import { Callout } from "../components/headings";
import { ViewerError, ViewerLoading } from "./ViewerStates";
import { plot_frames } from "./moment";
import { px, useRoom } from "./room";
import { EMPTY, read_table } from "./csv/parse";
import { MAX_POINTS, ROWS, axis_choices, axis_column, curve_columns, curves_figure, opens_on, plan_plots } from "./csv/curves";
import { SAME, STATUS_NAMES, compare_tables, key_columns } from "./csv/compare";
import styles from "./csv-viewer.module.css";
import { plural_number } from "../utils/plural";

// Apart: people who look at a table don't download Plotly (4 MB), nor AG Grid for curves
const PlotComparison = loadable(() => import('./plotly/PlotComparison'), { fallback: () => <ViewerLoading height={300}/> });
const CsvTable = loadable(() => import('./csv/CsvTable'), { fallback: () => <ViewerLoading height={120}/> });
const TextViewer = loadable(() => import('./textViewer'), { fallback: () => <ViewerLoading/> });

const REFRESH_INTERVAL = 10 * 1000;
// More would take a browser's memory: about 2 million rows of 6 numbers
const MAX_BYTES = 64 * 1024 * 1024;

// The start of a file: { text, partial: whether there was more }
const read_start = async (url, signal, max_bytes = MAX_BYTES) => {
  const { data: body } = await http.get(url, { signal, responseType: 'stream' });
  if (!body) return { text: '', partial: false };
  const reader = body.getReader();
  const decoder = new TextDecoder();
  const parts = [];
  let bytes = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) return { text: parts.join('') + decoder.decode(), partial: false };
    parts.push(decoder.decode(value, { stream: true }));
    bytes += value.byteLength;
    if (bytes >= max_bytes) {
      reader.cancel().catch(() => {});
      return { text: parts.join(''), partial: true };
    }
  }
};

// => { table, partial } or { problem: why it isn't a table }
export const tableQuery = (url, path, { is_running = false } = {}) => queryOptions({
  queryKey: ['file', url, 'csv'],
  queryFn: async ({ signal }) => {
    const { text, partial } = await read_start(url, signal);
    try {
      return { table: await read_table(text, { path, partial, signal }), partial };
    } catch (error) {
      if (signal.aborted) throw error;
      return { problem: error.message };
    }
  },
  enabled: !!url,
  staleTime: fileQuery(url, { is_running }).staleTime,
  refetchInterval: is_running ? REFRESH_INTERVAL : false,
  // rows by the million: not compared with the previous ones, nor kept long
  structuralSharing: false,
  gcTime: 60 * 1000,
});

const no_others = [];
const tables_of = queries => queries.map(query => ({ table: query.data?.table, is_loading: query.isLoading }));
const list = names => names.length > 6 ? `${names.slice(0, 5).join(', ')} and ${names.length - 5} more` : names.join(', ');
const names_of = value => value === undefined || value === null ? undefined : [].concat(value).map(String);

const Select = ({ label, ...props }) => <label className={styles.select}>{label} <HTMLSelect minimal {...props} aria-label={label}/></label>;


// Plots are drawn one after the other: files with hundreds of columns show the first ones, and the others on demand
const SHOWN_AT_FIRST = 12;

// plan: which columns share a plot, by default those with close values. log: whether plots can have a log axis. x_axis: Plotly's settings of the axis. The signals' viewer gives them (signals-viewer.jsx)
export const Curves = ({ sides, missing, x, x_axis, columns, plan, log = true, shown_at_first = SHOWN_AT_FIRST, width, room, fit, layout, side_by_side, project, name, path, config, is_dark, frames }) => {
  const together = usePrefsStore(state => state.plotsZoomTogether !== false);
  const [show_all, setShowAll] = useState(false);
  const { table } = sides[0];
  const names = useMemo(() => {
    // those only a reference has come last
    const all = sides.flatMap(side => curve_columns(side.table, x, columns));
    return [...new Set(all)];
  }, [sides, x, columns]);
  const shown = show_all ? names : names.slice(0, shown_at_first);
  const nb_shown = shown.length;
  const figures = useMemo(() => {
    const tables = sides.map(side => side.table), drawn = names.slice(0, nb_shown);
    const plots = plan ? plan(drawn) : plan_plots(tables, drawn, { log });
    return sides.map(({ table, ...side }) => ({ ...side, figure: curves_figure(table, plots, { x, x_axis, width }) }));
  }, [sides, names, nb_shown, plan, log, x, x_axis, width]);
  const axis = axis_column(table, x);
  const nb_points = Math.max(...sides.map(side => side.table.length));
  return <>
    <PlotComparison
      sides={figures} missing={missing} width={width} room={room} fit={fit} layout={layout} side_by_side={side_by_side}
      project={project} plot={name ?? path} name={name} path={path} config={config}
      group={together ? `csv:${path}:${axis >= 0 ? table.columns[axis].name : ''}` : `csv-card:${sides[0].url}`} together={together} is_dark={is_dark} frames={frames}
    />
    {names.length > nb_shown && <Button size="small" variant="minimal" icon="chevron-down" onClick={() => setShowAll(true)}>
      Show the {plural_number(names.length - nb_shown, 'other column')}
    </Button>}
    {nb_points > MAX_POINTS && <p className={styles.note}>
      {plural_number(nb_points, 'row')}, drawn with {MAX_POINTS.toLocaleString('en-US')} points per curve: the lowest and highest values of each step, so a spike still shows.
    </p>}
  </>;
};


// Longer tables open on the rows that differ, like diffs hide the lines that don't
const LONG_TABLE = 20;
// A search in more rows than this would freeze the page: the columns' own filters do it
const MAX_SEARCHED = 200_000;
const BY_POSITION = '[]';

// The comparison of two tables, and the tables it's about: null while it's made
const useTablesCompared = (table, ref, keys, tolerance) => {
  const [done, setDone] = useState(null);
  const wanted = JSON.stringify([keys, tolerance]);
  useEffect(() => {
    if (!ref) return undefined;
    const controller = new AbortController();
    const [keys, tolerance] = JSON.parse(wanted);
    compare_tables(table, ref, { keys, tolerance, signal: controller.signal }).then(
      comparison => !controller.signal.aborted && setDone({ comparison, table, ref, wanted }),
      error => { if (!controller.signal.aborted) setDone({ error, table, ref, wanted }); },
    );
    return () => controller.abort();
  }, [table, ref, wanted]);
  const is_current = !!ref && done?.table === table && done.ref === ref && done.wanted === wanted;
  return is_current ? done : null;
};

const ComparedTable = ({ table, ref_table, reference, columns, row_key, tolerance, height, path }) => {
  const [chosen_key, setChosenKey] = useState(null);
  const [chosen_rows, setChosenRows] = useState(null);
  const [filter, setFilter] = useState('');
  const deferred_filter = useDeferredValue(filter);
  const keys = useMemo(() => ref_table ? key_columns(table, ref_table, chosen_key ?? row_key) : [], [table, ref_table, chosen_key, row_key]);
  const compared = useTablesCompared(table, ref_table, keys, tolerance ?? null);
  if (ref_table && !compared) return <ViewerLoading height={120}/>;
  if (compared?.error) return <ViewerError path={path} error={compared.error}/>;

  const comparison = compared?.comparison;
  const nb_differences = comparison ? comparison.length - comparison.counts[SAME] : 0;
  const shown = chosen_rows ?? (nb_differences > 0 && table.length > LONG_TABLE ? 'differences' : 'all');
  const key_value = JSON.stringify(keys);
  const key_options = comparison ? [
    { value: BY_POSITION, label: 'their position' },
    ...(keys.length > 1 ? [{ value: key_value, label: keys.join(', ') }] : []),
    ...table.columns.filter((_, c) => comparison.ref_columns[c] >= 0).map(({ name }) => ({ value: JSON.stringify([name]), label: name })),
  ] : [];
  const can_search = table.length > 10 && table.length <= MAX_SEARCHED;
  const counts = comparison ? [1, 2, 3].filter(status => comparison.counts[status] > 0).map(status => `${comparison.counts[status].toLocaleString('en-US')} ${STATUS_NAMES[status]}`) : [];
  return <>
    <div className={styles.toolbar}>
      {comparison && nb_differences > 0 && table.length > 1 && <SegmentedControl
        size="small" aria-label="Rows shown" value={shown} onValueChange={setChosenRows}
        options={[{ value: 'all', label: `All ${plural_number(comparison.length, 'row')}` }, { value: 'differences', label: `Differences (${nb_differences.toLocaleString('en-US')})` }]}
      />}
      <span className={styles.summary}>
        {!comparison ? plural_number(table.length, 'row')
          : nb_differences === 0 ? <Tag minimal icon="tick">{tolerance ? `Same as ${reference}, within the tolerance` : `Same values as ${reference}`}</Tag>
          : <>{counts.join(', ')}, compared with {reference}</>}
      </span>
      {comparison && table.columns.length > 1 && <Select label="Rows matched by" value={key_value} options={key_options} onChange={e => setChosenKey(JSON.parse(e.target.value))}/>}
      {can_search && <InputGroup size="small" leftIcon="search" placeholder="Filter rows" aria-label="Filter rows" value={filter} onChange={e => setFilter(e.target.value)} style={{ width: 150 }}/>}
    </div>
    <CsvTable
      key={key_value} table={table} comparison={comparison} columns={columns} only_differences={shown === 'differences'} filter={can_search ? deferred_filter : ''}
      names={{ reference }} height={height} label={path}
    />
    {comparison && comparison.only_new.length > 0 && <p className={styles.note}>{comparison.only_new.length === 1 ? 'Column' : 'Columns'} {reference} doesn't have: {list(comparison.only_new)}.</p>}
    {comparison && comparison.only_ref.length > 0 && <p className={styles.note}>{comparison.only_ref.length === 1 ? 'Column' : 'Columns'} only {reference} has: {list(comparison.only_ref)}.</p>}
  </>;
};


const VIEW_NAMES = { curves: 'Curves', table: 'Table', text: 'Text' };

// - csv: what people chose, by visualization: { [name or path]: { view, x } }, for all the runs' cards and in the URL
// - others: the references shown together with the one compared, on the curves. The table compares with one.
// - fallback_to_text: the file was picked by its extension, without `type: csv`
const CsvViewer = ({ csv, onControlsChange, fallback_to_text, ...props }) => {
  const { output_new, output_ref, others = no_others, path, path_ref = path, style, labels: labels_, x: x_config, columns: columns_config, row_key, tolerance, layout, side_by_side, name, project, config, manifests, moment, frame_axis } = props;
  const labels = useLabels(labels_);
  const is_dark = useIsDark();
  const [room_ref, room] = useRoom();
  const [local, setLocal] = useState({});
  const id = name ?? path;
  const chosen = { ...csv?.[id], ...local };
  const choose = change => {
    if (!onControlsChange) return setLocal({ ...local, ...change });
    onControlsChange({ csv: { ...csv, [id]: { ...csv?.[id], ...change } } });
  };

  const url_new = run_file_url(output_new, path);
  const is_compared = !!url_new && !!output_ref?.output_dir_url && output_ref.id !== output_new?.id;
  const url_ref = is_compared ? run_file_url(output_ref, path_ref) : undefined;
  const query_new = useQuery(tableQuery(url_new, path, { is_running: is_running(output_new) }));
  // without the reference's file, we show the new one alone
  const query_ref = useQuery(tableQuery(url_ref, path_ref, { is_running: is_running(output_ref) }));
  const url_other = other => other.manifest?.[path] && url_new ? run_file_url(other.output, path) : undefined;
  const tables_others = useQueries({
    combine: tables_of,
    queries: others.map(other => tableQuery(url_other(other), path, { is_running: is_running(other.output) })),
  });

  const table = query_new.data?.table;
  const ref_table = query_ref.data?.table;
  const sides = useMemo(() => table ? [
    { id: 'new', label: labels.new, color: plot_color(labels.colors.new, is_dark), table, url: url_new },
    ...(ref_table ? [{ id: 'reference', label: labels.reference, color: plot_color(labels.colors.reference, is_dark), table: ref_table, url: url_ref }] : []),
    ...others.flatMap((other, i) => tables_others[i]?.table
      ? [{ id: `reference ${other.id ?? other.key}`, label: other.label, color: plot_color(other.color, is_dark), table: tables_others[i].table, url: run_file_url(other.output, path) }]
      : []),
  ] : [], [labels, is_dark, table, ref_table, others, tables_others, url_new, url_ref, path]);
  // the same arrays while qaboard.yaml says the same
  const columns_key = JSON.stringify(names_of(columns_config) ?? []);
  const columns = useMemo(() => JSON.parse(columns_key), [columns_key]);

  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>;
  if (!url_new || query_new.isPending || query_ref.isLoading || tables_others.some(other => other.is_loading) || others.some(other => other.loading))
    return <ViewerLoading height={style?.height}/>;

  const as_text = <TextViewer {...props}/>;
  const { problem, partial } = query_new.data;
  if (!table) return <>
    <Callout compact icon="info-sign" style={{ marginBottom: 6 }}>
      {problem === EMPTY ? 'This file is empty.'
        : <>Shown as text: {fallback_to_text ? "this file isn't a table" : <><code>{path}</code> isn't a table the viewer reads</>}, {problem}.</>}
    </Callout>
    {as_text}
  </>;

  const has_curves = table.length > 1 && curve_columns(table, chosen.x ?? x_config, columns).length > 0;
  const by_default = opens_on(table, { x: x_config, columns, row_key });
  const views = ['curves', 'table', 'text'].filter(view => view !== 'curves' || has_curves);
  const view = views.includes(chosen.view) ? chosen.view : views.includes(by_default) ? by_default : 'table';
  const x = chosen.x ?? x_config;
  const axis = axis_column(table, x);
  const fit = width => typeof width === 'number' ? Math.min(width, room) : width;
  const width = fit(px(style?.width, 840, room));
  const total_size = manifests?.new?.[path]?.st_size;
  const missing = [...(is_compared && !ref_table ? [labels.reference] : []), ...others.filter((_, i) => !tables_others[i]?.table).map(other => other.label)];

  return <div data-testid="csv-viewer" className={styles.viewer}>
    <div ref={room_ref} aria-hidden style={{ height: 0 }}/>
    <div className={styles.toolbar}>
      <SegmentedControl
        size="small" aria-label={`Show ${path} as`} value={view} onValueChange={view => choose({ view: view === by_default ? undefined : view })}
        options={views.map(value => ({ value, label: VIEW_NAMES[value] }))}
      />
      {view === 'curves' && <Select
        label="X axis" value={axis >= 0 ? table.columns[axis].name : ROWS} onChange={e => choose({ x: e.target.value })}
        options={[...axis_choices(table).map(name => ({ value: name, label: name })), { value: ROWS, label: 'row number' }]}
      />}
      {is_running(output_new) && <Tag minimal intent="primary" icon="pulse">Live</Tag>}
    </div>
    {partial && view !== 'text' && <Callout compact intent="warning" icon="warning-sign" className={styles.partial}>
      Only the first {humanFileSize(MAX_BYTES, false)}{total_size ? ` of ${humanFileSize(total_size, false)}` : ''} are read: {plural_number(table.length, 'row')}. <a href={url_new} target="_blank" rel="noopener noreferrer">Open the whole file</a>
    </Callout>}
    {view === 'text' ? as_text
      : view === 'curves' ? <Curves
          sides={sides} missing={missing} x={x} columns={columns} width={width} room={style?.width ? undefined : room} fit={fit} layout={layout} side_by_side={side_by_side}
          project={project} name={name} path={path} config={config} is_dark={is_dark}
          frames={plot_frames({ output: output_new, manifest: manifests?.new, moment, axis: frame_axis, onControlsChange })}
        />
      : <ComparedTable table={table} ref_table={ref_table} reference={labels.reference} columns={columns} row_key={row_key} tolerance={tolerance} height={420} path={path}/>}
    {view !== 'text' && (table.before > 0 || table.uneven > 0) && <p className={`${styles.note} ${Classes.TEXT_MUTED}`}>
      {table.before > 0 && <>{table.before === 1 ? "The line before the table isn't" : `The ${plural_number(table.before, 'line')} before the table aren't`} shown. </>}
      {table.uneven > 0 && <>{plural_number(table.uneven, "line doesn't", "lines don't")} have {table.columns.length} cells. </>}
      See the text.
    </p>}
  </div>;
};

export default CsvViewer;
