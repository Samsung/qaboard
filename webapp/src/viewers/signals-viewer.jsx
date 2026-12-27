// S-parameters (Touchstone files) and the signals of SPICE's raw files, as curves on the references' axes. signals/ reads
// the files into tables of numbers, and the CSV viewer's curves draw them (csv-viewer.jsx). This loads the files, and keeps
// what people chose: the signals, magnitude or phase, and which simulation when the file has several.
//
// The options in qaboard.yaml: columns, the signals to show first, and layout, Plotly's.
import { useMemo, useState } from "react";
import { queryOptions, useQueries, useQuery } from "@tanstack/react-query";
import { Button, Checkbox, HTMLSelect, InputGroup, PopoverNext, SegmentedControl, Tag } from "@blueprintjs/core";

import { http } from "../api/http";
import { fileQuery } from "../api/queries";
import { is_running } from "../runStatus";
import { plot_color } from "../sideColors";
import { useIsDark } from "../theme";
import { useLabels } from "../hooks";
import { loadable } from "../utils/loadable";
import { Callout } from "../components/headings";
import { humanFileSize } from "./bit_accuracy/utils";
import { ViewerError, ViewerLoading } from "./ViewerStates";
import { Curves } from "./csv-viewer";
import { px, useRoom } from "./room";
import { read_spice } from "./signals/spice";
import { axis_name, axis_style, plan_ports, QUANTITIES, signals_table } from "./signals/table";
import { read_touchstone } from "./signals/touchstone";
import styles from "./csv-viewer.module.css";

const TextViewer = loadable(() => import('./textViewer'), { fallback: () => <ViewerLoading/> });

const READERS = {
  touchstone: (bytes, path) => [read_touchstone(new TextDecoder().decode(bytes), path)],
  spice: bytes => read_spice(bytes),
};
const REFRESH_INTERVAL = 10 * 1000;
// More would take a browser's memory
const MAX_BYTES = 256 * 1024 * 1024;
const is_too_large = (manifest, path) => manifest?.[path]?.st_size > MAX_BYTES;

// => { plots } or { problem: why it can't be read }
const signalsQuery = (url, path, format, { is_running = false } = {}) => queryOptions({
  queryKey: ['file', url, 'signals', format],
  queryFn: async ({ signal }) => {
    const { data } = await http.get(url, { signal, responseType: 'arraybuffer' });
    try {
      return { plots: READERS[format](new Uint8Array(data), path) };
    } catch (error) {
      return { problem: error.message };
    }
  },
  enabled: !!url,
  staleTime: fileQuery(url, { is_running }).staleTime,
  refetchInterval: is_running ? REFRESH_INTERVAL : false,
  // millions of numbers: not compared with the previous ones, nor kept long
  structuralSharing: false,
  gcTime: 60 * 1000,
});

// More are a click away: simulations save every node of a circuit
const SHOWN_AT_FIRST = 16;
// The names asked for, however they're written: V(out) and v(OUT) are the same node
const named = (signals, wanted) => signals.filter(({ name }) => wanted.some(other => String(other).toLowerCase() === name.toLowerCase())).map(({ name }) => name);

const SignalsPicker = ({ signals, shown, what, onChange }) => {
  const [search, setSearch] = useState('');
  const found = signals.filter(({ name }) => name.toLowerCase().includes(search.toLowerCase()));
  const toggle = name => onChange(signals.map(signal => signal.name).filter(other => (other === name) !== shown.includes(other)));
  return <PopoverNext placement="bottom-start" content={<div style={{ padding: 10, width: 240 }}>
    {signals.length > 10 && <InputGroup size="small" leftIcon="search" placeholder="Find…" aria-label={`Find among the ${what}`} value={search} onChange={event => setSearch(event.target.value)}/>}
    <div style={{ maxHeight: 260, overflow: 'auto', margin: '6px 0' }}>
      {found.map(({ name }) => <Checkbox key={name} checked={shown.includes(name)} label={name} onChange={() => toggle(name)} style={{ marginBottom: 4 }}/>)}
    </div>
    <Button size="small" variant="minimal" onClick={() => onChange([...new Set([...shown, ...found.map(({ name }) => name)])])}>Select all</Button>
    <Button size="small" variant="minimal" onClick={() => onChange(shown.filter(name => !found.some(signal => signal.name === name)))}>None</Button>
  </div>}>
    <Button size="small" variant="minimal" icon="timeline-line-chart" endIcon="caret-down">{shown.length === signals.length ? `${signals.length} ${what}` : `${shown.length} of ${signals.length} ${what}`}</Button>
  </PopoverNext>;
};

const no_others = [];
const plots_of = queries => queries.map(query => ({ plots: query.data?.plots, is_loading: query.isLoading }));

// - format: 'touchstone' or 'spice'
// - signals: what people chose, by visualization: { [name or path]: { plot, quantity, shown } }, for all the runs' cards
//   and in the URL
const SignalsViewer = ({ signals: choices, onControlsChange, format, ...props }) => {
  const { output_new, output_ref, others = no_others, path, path_ref = path, style, labels: labels_, columns, layout, side_by_side, name, project, config, manifests } = props;
  const labels = useLabels(labels_);
  const is_dark = useIsDark();
  const [room_ref, room] = useRoom();
  const [local, setLocal] = useState({});
  const id = name ?? path;
  const chosen = { ...choices?.[id], ...local };
  const choose = change => {
    if (!onControlsChange) return setLocal({ ...local, ...change });
    onControlsChange({ signals: { ...choices, [id]: { ...choices?.[id], ...change } } });
  };

  const too_large = is_too_large(manifests?.new, path);
  const url_new = output_new?.output_dir_url && path && !too_large ? `${output_new.output_dir_url}/${path}` : undefined;
  const is_compared = !!url_new && !!output_ref?.output_dir_url && output_ref.id !== output_new?.id;
  const url_ref = is_compared && !is_too_large(manifests?.reference, path_ref) ? `${output_ref.output_dir_url}/${path_ref}` : undefined;
  const query_new = useQuery(signalsQuery(url_new, path, format, { is_running: is_running(output_new) }));
  // without the reference's file, we show the new one alone
  const query_ref = useQuery(signalsQuery(url_ref, path_ref, format, { is_running: is_running(output_ref) }));
  const url_other = other => other.output?.output_dir_url && other.manifest?.[path] && !is_too_large(other.manifest, path) && url_new ? `${other.output.output_dir_url}/${path}` : undefined;
  const files_others = useQueries({
    combine: plots_of,
    queries: others.map(other => signalsQuery(url_other(other), path, format, { is_running: is_running(other.output) })),
  });

  const plots = query_new.data?.plots;
  const plots_ref = query_ref.data?.plots;
  const index = plots?.[chosen.plot] ? chosen.plot : 0;
  const plot = plots?.[index];
  const quantity = plot?.is_complex && QUANTITIES[chosen.quantity] ? chosen.quantity : 'magnitude';
  const sides = useMemo(() => {
    if (!plot) return [];
    // a file's simulations: the same place, if it's the same analysis
    const same = plots => plots?.[index]?.name === plot.name ? plots[index] : plots?.find(({ name }) => name === plot.name);
    const side = (id, label, color, found, url) => found ? [{ id, label, color: plot_color(color, is_dark), table: signals_table(found, quantity), url }] : [];
    return [
      ...side('new', labels.new, labels.colors.new, plot, url_new),
      ...side('reference', labels.reference, labels.colors.reference, same(plots_ref), url_ref),
      ...others.flatMap((other, i) => side(`reference ${other.id ?? other.key}`, other.label, other.color, same(files_others[i]?.plots), `${other.output?.output_dir_url}/${path}`)),
    ];
  }, [plot, index, quantity, plots_ref, others, files_others, labels, is_dark, url_new, url_ref, path]);
  const x_axis = useMemo(() => plot && plot.length > 0 ? axis_style(plot.x) : undefined, [plot]);
  const ports_unit = sides[0]?.table.columns[1]?.unit;
  const plan = useMemo(() => format === 'touchstone' ? names => plan_ports(plot, ports_unit, names) : undefined, [format, plot, ports_unit]);

  if (too_large) return <Callout compact icon="info-sign">
    <code>{path}</code> has {humanFileSize(manifests.new[path].st_size, false)}: the viewer reads up to {humanFileSize(MAX_BYTES, false)}. Save fewer signals.
  </Callout>;
  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>;
  if (!url_new || query_new.isPending || query_ref.isLoading || files_others.some(file => file.is_loading) || others.some(other => other.loading))
    return <ViewerLoading height={style?.height}/>;
  if (!plot) return <>
    <Callout compact icon="info-sign" style={{ marginBottom: 6 }}>Can't read <code>{path}</code>: {query_new.data.problem}.</Callout>
    {format === 'touchstone' && <TextViewer {...props}/>}
  </>;

  const wanted = chosen.shown ?? (columns ? named(plot.signals, [].concat(columns)) : []);
  const shown = chosen.shown || wanted.length > 0 ? wanted : plot.signals.slice(0, SHOWN_AT_FIRST).map(({ name }) => name);
  const view = format === 'touchstone' && chosen.view === 'text' ? 'text' : quantity;
  const views = [...(plot.is_complex ? Object.entries(QUANTITIES) : []), ...(format === 'touchstone' ? [['text', 'Text']] : [])];
  const fit = width => typeof width === 'number' ? Math.min(width, room) : width;
  const missing = [
    ...(is_compared && !sides.some(side => side.id === 'reference') ? [labels.reference] : []),
    ...others.filter(other => !sides.some(side => side.id === `reference ${other.id ?? other.key}`)).map(other => other.label),
  ];

  return <div data-testid="signals-viewer" className={styles.viewer}>
    <div ref={room_ref} aria-hidden style={{ height: 0 }}/>
    <div className={styles.toolbar}>
      {plots.length > 1 && <HTMLSelect
        minimal aria-label="Simulation" value={index} onChange={event => choose({ plot: Number(event.target.value) })}
        options={plots.map(({ name }, value) => ({ value, label: name }))}
      />}
      {views.length > 0 && <SegmentedControl
        size="small" aria-label={`Show ${path} as`} value={view}
        onValueChange={value => choose(value === 'text' ? { view: 'text' } : { view: undefined, quantity: value === 'magnitude' ? undefined : value })}
        options={views.map(([value, label]) => ({ value, label }))}
      />}
      {view !== 'text' && plot.signals.length > 1 && <SignalsPicker what={format === 'touchstone' ? 'parameters' : 'signals'} signals={plot.signals} shown={shown} onChange={shown => choose({ shown })}/>}
      {is_running(output_new) && <Tag minimal intent="primary" icon="pulse">Live</Tag>}
    </div>
    {plot.truncated && <p className={styles.note}>The file is cut short: it has {plot.length.toLocaleString('en-US')} points, fewer than it says.</p>}
    {view === 'text' ? <TextViewer {...props}/>
      : plot.length < 2 ? <p className={styles.note}>{plot.name} has {plot.length === 1 ? 'one point' : 'no points'}: there is no curve to draw.</p>
      : shown.length === 0 ? <p className={styles.note}>Pick the signals to show.</p>
      : <Curves
          sides={sides} missing={missing} x={axis_name(plot.x)} x_axis={x_axis} columns={shown} plan={plan} log={false} shown_at_first={Infinity}
          width={fit(px(style?.width, '840'))} room={style?.width ? undefined : room} fit={fit} layout={layout} side_by_side={side_by_side}
          project={project} name={name} path={path} config={config} is_dark={is_dark}
        />}
  </div>;
};

export default SignalsViewer;
