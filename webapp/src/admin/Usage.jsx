// Admin → Usage: who uses QA-Board, how much, and for what, from the usage events the web app and the `qa` CLI send
// (docs/design/usage-analytics.md). The period and the project filter are in the URL (?period=30d&project=), for
// every tab (/admin/usage/<tab>: summary, people, groups, projects); the People tab's activity too (?activity=).
// A tab asks only for its own numbers: each is seconds of SQL on large servers.
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useLocation } from "react-router";
import { useQuery } from "@tanstack/react-query";
import { AnchorButton, Button, ButtonGroup, Card, Classes, Colors, HTMLTable, InputGroup, Intent, Tag, Tooltip } from "@blueprintjs/core";
import { DateTime } from "luxon";
import styled from "styled-components";

import { history, Link } from "../routing/router";
import Plot, { hoverPlot, unhoverPlot } from "../components/Plot";
import { Loading } from "../components/states";
import { formatNumber } from "../activity/format";
import { project_url } from "../routing/selection";
import { useIsDark } from "../design/theme";
import { useAppName } from "../hooks/server";
import { AdminError } from "./states";
import { usageSummaryQuery, usageTimeseriesQuery, usageGroupsQuery, usageProjectsQuery, usageCsvUrl } from "./api";
import { AdminTabs, useAdminTab } from "./AdminTabs";
import { UsagePeople } from "./UsagePeople";
import { Heading } from "../components/headings";
import { SortHeader, sortRows, useSort } from "../components/sortable";


export const periods = [
  { id: '7d', label: '7 days', days: 7 },
  { id: '30d', label: '30 days', days: 30 },
  { id: '90d', label: '90 days', days: 90 },
  { id: '12m', label: '12 months', days: 365 },
];
const default_period = '30d';

export const readFilters = search => {
  const params = new URLSearchParams(search);
  const period = periods.find(p => p.id === params.get('period')) ? params.get('period') : default_period;
  return { period, project: params.get('project') ?? '', activity: params.get('activity') ?? '' };
};

// `pathname`: the tab's
const writeFilters = (pathname, { period, project, activity }) => {
  const params = new URLSearchParams();
  if (period && period !== default_period) params.set('period', period);
  if (project) params.set('project', project);
  if (activity) params.set('activity', activity);
  const query = params.toString();
  history.replace(`${pathname}${query ? `?${query}` : ''}`);
};

export const usage_tabs = [
  { id: 'summary', title: 'Summary', icon: 'dashboard' },
  { id: 'people', title: 'People', icon: 'people' },
  { id: 'groups', title: 'Groups', icon: 'inherited-group' },
  { id: 'projects', title: 'Projects', icon: 'projects' },
];

// The API's parameters for a period: the last N days, until today. Buckets are days, weeks past 90 days.
// The server counts in UTC days: so do we, else the evening's events are missing west of Greenwich.
export const paramsFor = ({ period, project }, now = DateTime.utc()) => {
  const { days } = periods.find(p => p.id === period) ?? periods[1];
  return {
    since: now.minus({ days: days - 1 }).toISODate(),
    until: now.toISODate(),
    project: project || undefined,
    bucket: days > 90 ? 'week' : 'day',
  };
};


const Counts = styled.div`
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 12px;
  margin-bottom: 20px;

  .count {
    font-size: 28px;
    font-weight: 600;
    line-height: 1.2;
    font-variant-numeric: tabular-nums;
    /* big numbers: the period before goes under, not out of the tile */
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    column-gap: 6px;
  }
  .previous {
    font-size: 12px;
    font-weight: normal;
    white-space: nowrap;
  }
`;

// The headline numbers, and what they were the period before
const tiles = [
  { section: 'People', items: [
    { key: 'users', label: 'Active users' },
    { key: 'web_users', label: 'In the web app' },
    { key: 'cli_users', label: 'With the CLI' },
    { key: 'new_users', label: 'New users' },
  ] },
  { section: 'Looking', items: [
    { key: 'commits_viewed', label: 'Commits looked at' },
    { key: 'comparisons', label: 'Comparisons' },
    { key: 'outputs_opened', label: 'Outputs opened' },
    { key: 'image_viewer_uses', label: 'Image viewer features used' },
  ] },
  { section: 'Doing', items: [
    { key: 'batches_started', label: 'Batches started by people' },
    { key: 'cli_commands', label: 'qa commands' },
    { key: 'exports', label: 'Exports' },
    { key: 'milestones', label: 'Milestones saved' },
  ] },
  // from the runs and batches themselves, not from usage events: the CI's are counted too
  { section: 'Runs', items: [
    { key: 'runs', label: 'Runs', detail: counts => byOrigin(counts?.runs_by_origin) },
    { key: 'ci_runs', label: 'Runs from the CI' },
    { key: 'people_runs', label: 'Runs started by people', detail: counts => byOrigin(counts?.runs_by_origin, ['webapp', 'local']) },
    { key: 'batches', label: 'Batches with runs', detail: counts => byOrigin(counts?.batches_by_origin) },
  ] },
];

// Where runs and batches come from (backend/origins.py); older ones may not say
export const origin_labels = { ci: 'from the CI', webapp: 'from the web app', local: 'from terminals', unknown: 'unknown' };
export const byOrigin = (by_origin, only) => by_origin && Object.entries(by_origin)
  .filter(([origin, n]) => n > 0 && (!only || only.includes(origin)))
  .map(([origin, n]) => `${formatNumber(n)} ${origin_labels[origin] ?? origin}`).join(', ');

const kind_labels = { tuning: 'tuning', automated_tuning: 'automated tuning', run_tests: 'run tests', redo: 'redo', cli: 'qa batch' };

const Tile = ({ label, value, previous, detail, loading }) => <Card compact>
  <div className={`count${loading ? ` ${Classes.SKELETON}` : ''}`}>
    {value === undefined || value === null ? '—' : formatNumber(value)}
    {typeof previous === 'number' && <span className={`previous ${Classes.TEXT_MUTED}`} title="The period before">vs {formatNumber(previous)}</span>}
  </div>
  <div className={Classes.TEXT_MUTED}>{label}</div>
  {detail && <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, marginTop: 4 }}>{detail}</div>}
</Card>;

// `loading`: whether a section's numbers are coming, by section
const Summary = ({ counts, previous, loading }) => tiles.map(({ section, items }) => <section key={section} aria-label={section} aria-busy={loading(section) || undefined}>
  <Heading look={4}>{section}</Heading>
  <Counts>
    {items.map(({ key, label, detail: detailOf }) => {
      const by_kind = key === 'batches_started' ? counts?.batches_started_by_kind : null;
      const detail = detailOf ? detailOf(counts) : by_kind && Object.entries(by_kind).filter(([, n]) => n > 0).map(([kind, n]) => `${formatNumber(n)} ${kind_labels[kind] ?? kind}`).join(', ');
      return <Tile key={key} label={label} value={counts?.[key]} previous={previous?.[key]} detail={detail || undefined} loading={loading(section)}/>;
    })}
  </Counts>
</section>);


// Charts: Plotly, for the hover label (the date and every series' value there), the legend that hides series, and
// axes that pick their own ticks. It is downloaded with the first chart (components/Plot) and follows the theme.
// The colors are in a fixed order, told apart by color-blind readers too: a series keeps its color in every chart.
export const chart_colors = [Colors.BLUE3, Colors.ORANGE3, Colors.TURQUOISE3];

const activity_series = [
  { key: 'web_users', label: 'Users in the web app', color: chart_colors[0] },
  { key: 'cli_users', label: 'Users with the CLI', color: chart_colors[1] },
  { key: 'commits_viewed', label: 'Commits looked at', color: chart_colors[2] },
];
const work_series = [
  { key: 'batches_started', label: 'Batches started', color: chart_colors[0] },
  { key: 'cli_commands', label: 'qa commands', color: chart_colors[1] },
];
const runs_series = [
  { key: 'ci_runs', label: 'Runs from the CI', color: chart_colors[0] },
  { key: 'people_runs', label: 'Runs started by people', color: chart_colors[1] },
];

// Buckets are UTC days, or weeks that start on Mondays
export const bucket_label = (start, bucket) => {
  const date = DateTime.fromISO(start, { zone: 'utc' });
  if (!date.isValid) return start;
  return bucket === 'week' ? `Week of ${date.toFormat('MMM d, yyyy')}` : date.toFormat('ccc, MMM d, yyyy');
};

// kind: "line" or "bar" (side by side). series: [{key, label, color}], over the buckets
export const usageFigure = ({ kind, buckets, series, bucket, dark = false }) => {
  const x = buckets.map(b => b.start);
  const max = Math.max(0, ...buckets.flatMap(b => series.map(s => b[s.key] ?? 0)));
  const data = series.map(s => ({
    type: kind === 'bar' ? 'bar' : 'scatter',
    name: s.label,
    meta: s.key,
    x,
    y: buckets.map(b => b[s.key] ?? 0),
    ...(kind === 'bar'
      ? { marker: { color: s.color } }
      // a dot per day, as long as they don't crowd the line
      : { mode: buckets.length <= 31 ? 'lines+markers' : 'lines', line: { color: s.color, width: 2 }, marker: { color: s.color, size: 6 } }),
    // the value first: readers know the series, they want the number
    hovertemplate: `<b>%{y:,}</b>  ${s.label}<extra></extra>`,
  }));
  const layout = {
    autosize: true,
    height: 240,
    // the axes and the legend take the room they need
    margin: { l: 4, r: 8, t: 4, b: 4 },
    font: { family: 'inherit', size: 12 },
    // on the page's background. Plotly outlines the hover line with the plot's background, white if transparent
    paper_bgcolor: 'rgba(0,0,0,0)',
    plot_bgcolor: dark ? Colors.DARK_GRAY1 : 'rgba(0,0,0,0)',
    hovermode: 'x unified',
    // the nearest day or week, wherever the pointer is: not only near the points
    hoverdistance: -1,
    spikedistance: -1,
    // the dark theme has its own (components/PlotlyPlot), the default would be transparent like the background
    hoverlabel: dark ? { font: { size: 12 } } : { bgcolor: Colors.WHITE, bordercolor: Colors.LIGHT_GRAY1, font: { size: 12, color: Colors.DARK_GRAY1 } },
    // no zoom: the period buttons pick the dates, and on phones the page scrolls over the charts
    dragmode: false,
    legend: { orientation: 'h', x: 0, xanchor: 'left', y: 1.02, yanchor: 'bottom' },
    xaxis: {
      type: 'date', fixedrange: true, automargin: true, showgrid: false, ticks: 'outside', ticklen: 4,
      // the hover label's title
      hoverformat: bucket === 'week' ? 'Week of %b %-d, %Y' : '%a, %b %-d, %Y',
      showspikes: true, spikemode: 'across', spikesnap: 'hovered data', spikethickness: 1, spikedash: 'solid', spikecolor: Colors.GRAY3,
    },
    yaxis: {
      fixedrange: true, automargin: true, rangemode: 'tozero', zeroline: false, separatethousands: true,
      // counts: no half ticks, and an axis when everything is 0
      ...(max <= 5 ? { dtick: 1 } : {}),
      ...(max === 0 ? { range: [0, 1] } : {}),
    },
    bargap: 0.25,
    bargroupgap: 0.1,
    barcornerradius: 2,
  };
  return { data, layout };
};

const config = { displayModeBar: false, displaylogo: false, scrollZoom: false, doubleClick: false, showTips: false };
// On phones Plotly counts a tap, and the mouse events that the browser sends after it, as a double click: that hides
// the hover label, and isolates a series in the legend instead of hiding it
const touch_config = { ...config, doubleClickDelay: 0 };
const isTouch = () => typeof window !== 'undefined' && !!window.matchMedia?.('(hover: none)').matches;
const visually_hidden = { position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0 0 0 0)', whiteSpace: 'nowrap', margin: -1, padding: 0, border: 0 };

// What the hover label says, for screen readers
export const describeBucket = (b, series, bucket) => `${bucket_label(b.start, bucket)}: ${series.map(s => `${s.label} ${formatNumber(b[s.key] ?? 0)}`).join(', ')}`;

// The pointer shows the hover label, and so do the arrow keys when the chart has the focus
export const UsageChart = ({ title, kind, buckets, series, bucket }) => {
  const id = useId();
  const dark = useIsDark();
  const figure = useMemo(() => usageFigure({ kind, buckets: buckets ?? [], series, bucket, dark }), [kind, buckets, series, bucket, dark]);
  // the bucket read with the keyboard, and the one under the pointer: the keys continue from there
  const [index, setIndex] = useState(null);
  const hovered = useRef(null);
  const graph = useRef(null);
  if (!buckets?.length) return null;
  const show = i => {
    setIndex(i);
    hovered.current = i;
    // at the date, for the hover label of every series
    if (graph.current) hoverPlot(graph.current, { xval: DateTime.fromISO(buckets[i].start, { zone: 'utc' }).toMillis() });
  };
  const hide = () => {
    setIndex(null);
    if (graph.current) unhoverPlot(graph.current);
  };
  const onKeyDown = event => {
    const last = buckets.length - 1;
    const current = index ?? hovered.current;
    const next = {
      ArrowRight: current === null ? 0 : Math.min(last, current + 1),
      ArrowLeft: current === null ? last : Math.max(0, current - 1),
      Home: 0,
      End: last,
    }[event.key];
    if (next !== undefined) {
      event.preventDefault();
      show(next);
    } else if (event.key === 'Escape') hide();
  };
  return <figure style={{ margin: 0, minWidth: 0 }}>
    <figcaption id={`${id}-title`} className={Classes.HEADING} style={{ fontSize: 14, marginBottom: 4 }}>{title}</figcaption>
    {/* oxlint-disable-next-line jsx-a11y/no-noninteractive-element-interactions, jsx-a11y/no-noninteractive-tabindex -- a chart to read with the arrow keys, like with the pointer */}
    <div role="img" aria-labelledby={`${id}-title`} aria-describedby={`${id}-hint`} tabIndex={0} onKeyDown={onKeyDown} onBlur={hide} style={{ borderRadius: 3, WebkitTapHighlightColor: 'transparent' }}>
      <Plot
        data={figure.data}
        layout={figure.layout}
        config={isTouch() ? touch_config : config}
        useResizeHandler
        style={{ width: '100%', height: figure.layout.height }}
        onInitialized={(_, gd) => { graph.current = gd; }}
        onHover={event => { hovered.current = event.points?.[0]?.pointIndex ?? null; }}
        // The label where people tap, and for screen readers. After Plotly's own: on phones it computes it again
        // from the end of the touch, that has no position, and hides it (its hover labels wait 50 ms between updates)
        onClick={event => {
          const i = event.points?.[0]?.pointIndex;
          if (i !== undefined) setTimeout(() => show(i), 100);
        }}
      />
    </div>
    <span id={`${id}-hint`} style={visually_hidden}>The arrow keys read each {bucket === 'week' ? 'week' : 'day'}: its date and every value.</span>
    <span aria-live="polite" style={visually_hidden} data-testid="chart-reading">{index !== null && buckets[index] ? describeBucket(buckets[index], series, bucket) : ''}</span>
  </figure>;
};

const Charts = ({ params }) => {
  const { data, isPending, error, refetch } = useQuery(usageTimeseriesQuery(params, params.bucket));
  if (isPending) return <Loading label="Loading the trends"/>;
  if (error) return <AdminError error={error} refetch={refetch} what="the trends"/>;
  const buckets = data?.buckets ?? [];
  // the server fills the empty buckets: no events is every value at 0
  const empty = buckets.every(b => Object.entries(b).every(([key, value]) => key === 'start' || !value));
  if (empty) return <p className={Classes.TEXT_MUTED}>No usage events or runs in this period.</p>;
  const per = params.bucket === 'week' ? 'per week' : 'per day';
  return <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(360px, 100%), 1fr))', gap: 24, marginBottom: 24 }}>
    <UsageChart kind="line" title={`Active users and commits looked at, ${per}`} buckets={buckets} bucket={params.bucket} series={activity_series}/>
    <UsageChart kind="bar" title={`Batches started and qa commands, ${per}`} buckets={buckets} bucket={params.bucket} series={work_series}/>
    <UsageChart kind="bar" title={`Runs, ${per}`} buckets={buckets} bucket={params.bucket} series={runs_series}/>
  </div>;
};


// Leaderboards. Admin-only: users see only their own numbers (Settings → Activity).
const medals = ['#d99e0b', '#a7b6c2', '#c87619'];
const Rank = ({ rank }) => <td style={{ fontVariantNumeric: 'tabular-nums', fontWeight: 600, color: medals[rank - 1] }}>{rank}</td>;
const Num = ({ value }) => <td style={{ textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{formatNumber(value)}</td>;

const TableHeader = ({ title, count, noun, csv }) => <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 8 }}>
  <Heading look={4} style={{ margin: 0 }}>{title}</Heading>
  {typeof count === 'number' && <span className={Classes.TEXT_MUTED}>{formatNumber(count)} {noun}{count === 1 ? '' : 's'}</span>}
  <AnchorButton size="small" variant="minimal" icon="download" text="CSV" href={csv} download/>
</div>;

const SHOWN = 25;

// Columns: {label, key, numeric} or {label, render, sortBy: row => value}. The rank is the server's, the most active
// first: it stays with its row when people sort by another column.
const Table = ({ query, title, noun, csv, columns, rows, rowKey, empty }) => {
  const { data, isPending, error, refetch } = useQuery(query);
  const [all, setAll] = useState(false);
  const [sort, onSort] = useSort();
  const list = useMemo(() => (rows(data) ?? []).map((row, i) => ({ ...row, _rank: i + 1 })), [data, rows]);
  const by_label = Object.fromEntries(columns.map(c => [c.label, c]));
  const sorted = sortRows(list, sort, (row, label) => label === '#' ? row._rank : by_label[label]?.sortBy ? by_label[label].sortBy(row) : row[by_label[label]?.key]);
  return <section aria-label={title} style={{ marginBottom: 28, minWidth: 0 }}>
    <TableHeader title={title} count={data ? list.length : undefined} noun={noun} csv={csv}/>
    {isPending && <Loading label={`Loading the ${noun}s`}/>}
    {error && <AdminError error={error} refetch={refetch} what={`the ${noun}s`}/>}
    {data && (list.length === 0
      ? <p className={Classes.TEXT_MUTED}>{empty}</p>
      : <div style={{ overflowX: 'auto' }}>
        <HTMLTable compact striped style={{ width: '100%' }}>
          <thead><tr>
            <SortHeader column="#" sort={sort} onSort={onSort} style={{ width: 36 }} title="The most active first">#</SortHeader>
            {columns.map(c => <SortHeader key={c.label} column={c.label} sort={sort} onSort={onSort} numeric={c.numeric || c.sortNumeric}>{c.label}</SortHeader>)}
          </tr></thead>
          <tbody>
            {(all ? sorted : sorted.slice(0, SHOWN)).map(row => <tr key={rowKey(row)}>
              <Rank rank={row._rank}/>
              {columns.map(c => c.numeric ? <Num key={c.label} value={row[c.key]}/> : <td key={c.label}>{c.render(row)}</td>)}
            </tr>)}
          </tbody>
        </HTMLTable>
        {list.length > SHOWN && <Button
          variant="minimal"
          style={{ marginTop: 8 }}
          icon={all ? 'chevron-up' : 'chevron-down'}
          text={all ? `Show the first ${SHOWN}` : `Show all ${formatNumber(list.length)}`}
          onClick={() => setAll(!all)}
        />}
      </div>)}
  </section>;
};

const statuses = {
  active: { label: 'Active', intent: Intent.SUCCESS, title: 'People looked at its results' },
  ci_only: { label: 'CI only', intent: Intent.WARNING, title: 'The CI sends runs, but nobody looked at them in this period' },
  quiet: { label: 'Quiet', intent: Intent.NONE, title: 'No runs and no views in this period, some in the period before' },
  new: { label: 'New', intent: Intent.PRIMARY, title: 'Its first events are in this period' },
};
export const Status = ({ status }) => {
  const s = statuses[status] ?? { label: status, intent: Intent.NONE };
  return <Tooltip content={s.title} disabled={!s.title}><Tag minimal intent={s.intent}>{s.label}</Tag></Tooltip>;
};

const Groups = ({ params }) => <Table
  query={usageGroupsQuery(params)}
  title="Groups" noun="group"
  csv={usageCsvUrl('groups', params)}
  rows={data => data?.groups}
  rowKey={row => row.group_id}
  empty="No group had active members in this period. Groups come from single sign-on, LDAP, or Admin → Groups."
  columns={[
    { label: 'Group', render: row => <Link to={`/admin/groups/${row.group_id}`}>{row.name}</Link>, sortBy: row => row.name },
    { label: 'Active members', render: row => <span style={{ fontVariantNumeric: 'tabular-nums' }}>{formatNumber(row.active_members)} / {formatNumber(row.members)}</span>, sortBy: row => row.active_members, sortNumeric: true },
    { label: 'Active days', key: 'active_days', numeric: true },
    { label: 'Commits looked at', key: 'commits_viewed', numeric: true },
    { label: 'Batches started', key: 'batches_started', numeric: true },
    { label: 'qa commands', key: 'cli_commands', numeric: true },
  ]}
/>;

const Projects = ({ params }) => <Table
  query={usageProjectsQuery(params)}
  title="Projects" noun="project"
  csv={usageCsvUrl('projects', params)}
  rows={data => data?.projects}
  rowKey={row => row.project_id}
  empty="No project had runs or views in this period."
  columns={[
    { label: 'Project', render: row => <Link to={project_url(row.project_id)}>{row.project_id}</Link>, sortBy: row => row.project_id },
    { label: 'Status', render: row => <Status status={row.status}/>, sortBy: row => statuses[row.status]?.label ?? row.status },
    { label: 'People', key: 'people', numeric: true },
    { label: 'Commits looked at', key: 'commits_viewed', numeric: true },
    { label: 'Outputs opened', key: 'outputs_opened', numeric: true },
    { label: 'Batches started', key: 'batches_started', numeric: true },
    { label: 'qa commands', key: 'cli_commands', numeric: true },
    { label: 'Runs by people', key: 'people_runs', numeric: true },
    { label: 'CI runs', key: 'ci_runs', numeric: true },
  ]}
/>;


const Filters = ({ filters, setFilters }) => {
  // the URL changes a moment after users stop typing
  const [project, setProject] = useState(filters.project);
  // the URL changed by itself (back, forward, a link): the input follows
  const [from_url, setFromUrl] = useState(filters.project);
  if (from_url !== filters.project) {
    setFromUrl(filters.project);
    setProject(filters.project);
  }
  const latest = useRef({ filters, setFilters });
  useEffect(() => { latest.current = { filters, setFilters }; });
  useEffect(() => {
    if (project === latest.current.filters.project) return;
    const timer = setTimeout(() => latest.current.setFilters({ project }), 300);
    return () => clearTimeout(timer);
  }, [project]);
  return <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 12, marginBottom: 20 }}>
    <ButtonGroup aria-label="Period">
      {periods.map(p => <Button key={p.id} text={p.label} active={filters.period === p.id} aria-pressed={filters.period === p.id} onClick={() => setFilters({ period: p.id })}/>)}
    </ButtonGroup>
    <InputGroup
      leftIcon="projects"
      placeholder="Project or product…"
      aria-label="Filter by project"
      value={project}
      onChange={e => setProject(e.target.value)}
      style={{ width: 260 }}
      rightElement={project ? <Button variant="minimal" icon="cross" aria-label="Clear the project filter" onClick={() => { setProject(''); setFilters({ project: '' }); }}/> : undefined}
    />
  </div>;
};


// Plotly is ~1MB: downloaded with the numbers, not after them, else the charts spin once everything else shows
const prefetchPlotly = () => import("../components/PlotlyPlot").catch(() => {});

// The summary's parts, the period's and the period before's: asked at once, each shown when it comes. The runs are
// counted from the runs, the rest from the usage events: either can be the slow one on a server.
const SummaryTab = ({ params }) => {
  useEffect(() => { prefetchPlotly(); }, []);
  const events = useQuery(usageSummaryQuery(params, 'events'));
  const runs = useQuery(usageSummaryQuery(params, 'runs'));
  const events_before = useQuery(usageSummaryQuery(params, 'events', true));
  const runs_before = useQuery(usageSummaryQuery(params, 'runs', true));
  const counts = events.data || runs.data ? { ...events.data?.counts, ...runs.data?.counts } : undefined;
  const previous = events_before.data || runs_before.data ? { ...events_before.data?.counts, ...runs_before.data?.counts } : undefined;
  const loading = section => (section === 'Runs' ? runs : events).isPending;
  const error = [events, runs].find(q => q.error);
  return <>
    {error && <AdminError error={error.error} refetch={error.refetch} what="the usage"/>}
    {!(events.error && runs.error) && <Summary counts={counts} previous={previous} loading={loading}/>}
    <Charts params={params}/>
  </>;
};

export const Usage = () => {
  const location = useLocation();
  const filters = readFilters(location.search);
  const setFilters = changes => writeFilters(location.pathname, { ...filters, ...changes });
  const params = paramsFor(filters);
  const tab = useAdminTab(usage_tabs);
  const app_name = useAppName();
  return <section aria-label="Usage">
    <p className={Classes.TEXT_MUTED} style={{ marginTop: 0 }}>
      What people do with {app_name}: from the web app, and from the <code>qa</code> CLI on their machines (never the CI's).
      <strong> Runs</strong> counts every run and batch, the CI's apart from those people started.
      The CSV links export each table; the <code>usage_events_v</code> and <code>usage_daily_v</code> SQL views are for dashboards.
    </p>
    <Filters filters={filters} setFilters={setFilters}/>
    <AdminTabs section="usage" tabs={usage_tabs} selected={tab} keep={['period', 'project']} label="Usage">
      {tab.id === 'summary' && <SummaryTab params={params}/>}
      {tab.id === 'people' && <UsagePeople params={params} activity={filters.activity} onSelect={activity => setFilters({ activity })}/>}
      {tab.id === 'groups' && <Groups params={params}/>}
      {tab.id === 'projects' && <Projects params={params}/>}
    </AdminTabs>
  </section>;
};

export default Usage;
