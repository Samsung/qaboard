// The metrics of the project's Quality page: what it measures, how its reference branch does, what blocks a change.
// Everyone who sees the project reads it. Owners star the metrics shown first on every page, order them, say which way
// is better and how much change is tolerated, and start a gate rule from a row.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Classes, HTMLSelect, HTMLTable, InputGroup, Intent, Switch } from "@blueprintjs/core";
import { DateTime } from "luxon";

import { Link } from "../routing/router";
import { path_segment } from "../routing/selection";
import { useSiteConfig } from "../hooks/server";
import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { toRelative } from "../utils/dates";
import { Loading, QueryError } from "../components/states";
import { Callout, Heading } from "../components/headings";
import { format_metric, tolerance_text } from "../metrics/metricFormat";
import { projectMetricsQuery, saveMetrics } from "./api";
import { useUnsavedWarning } from "./useUnsavedWarning";
import {
  blocks_text, direction_text, form_from_metrics, is_tolerance_invalid, latest_text, metrics_from_form, move_star, quality_rows,
  set_direction, set_tolerance, toggle_star, usual_change_text,
} from "./quality";
import styles from "./MetricsTable.module.css";


// More rows are behind a button, and a filter: projects can have a metric per benchmark
const max_rows = 20;
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const runs_text = count => `${count} run${count === 1 ? '' : 's'}`;

// Whose numbers these are: "The latest results of main: 18 runs, 2 hours ago"
const Source = ({ project, recap }) => {
  const { batch, branch } = recap;
  if (!batch) return <p className={`${Classes.TEXT_MUTED} qa-muted-line`}>This project has no results yet: its metrics will show here.</p>;
  const date = batch.authored_datetime ? DateTime.fromISO(batch.authored_datetime, { zone: 'utc' }) : null;
  return <p className={`${Classes.TEXT_MUTED} qa-muted-line`}>
    {batch.is_reference ? <>The latest results of <code>{branch}</code></> : <>No results on <code>{branch}</code>: the project's latest</>}:{' '}
    <Link to={`/${path_segment(project)}/commit/${path_segment(batch.commit)}?batch=${encodeURIComponent(batch.label)}`}>
      {batch.message || batch.commit.slice(0, 8)}
    </Link>, {batch.more_runs ? `the first ${batch.runs} runs that worked` : `${runs_text(batch.runs)} that worked`}
    {date?.isValid && <>, {toRelative(date)}</>}.
  </p>;
};

// Who chose the metrics with a star
const ChosenBy = ({ form, default_key, can_manage }) => {
  if (form.key) return <>Key metrics are chosen here.</>;
  if (default_key.source === 'code') return <>Key metrics are those the code marks with <code>key=True</code>.</>;
  if (default_key.source === 'file') return <>Key metrics are those listed in the project's metrics file.</>;
  return <>
    Nobody chose key metrics{default_key.metrics.length > 0 && <>: QA-Board shows {default_key.metrics.slice(0, 3).join(', ')} first</>}.
    {can_manage && ' Click the stars to choose them.'}
  </>;
};

const directions = { code: undefined, higher: false, lower: true, neither: null };
const direction_value = ({ is_set, direction }) => !is_set ? 'code' : direction === true ? 'lower' : direction === false ? 'higher' : 'neither';

const Direction = ({ row, onChange }) => {
  const { is_set, code, guess, direction, metric, measured } = row;
  // checks and labels have no smaller nor larger values
  if (measured && measured.kind !== 'number') return <span className={styles.muted}>–</span>;
  if (!onChange) return direction === null
    ? <span className={styles.muted}>{is_set ? 'neither' : 'not declared'}</span>
    : `${direction_text(direction)}${!is_set && guess !== null ? ' (a guess)' : ''}`;
  return <HTMLSelect
    minimal
    aria-label={`Which way is better for ${metric}`}
    value={direction_value(row)}
    onChange={e => onChange(directions[e.currentTarget.value])}
    options={[
      { value: 'code', label: guess !== null ? `${direction_text(guess)} (a guess)` : code === null ? 'not declared' : `${direction_text(code)} (the code)` },
      { value: 'higher', label: 'higher' },
      { value: 'lower', label: 'lower' },
      { value: 'neither', label: 'neither' },
    ]}
  />;
};

// Changes within the tolerance are neither better nor worse. What the metric usually moves by helps to choose it
const Tolerance = ({ row, text, invalid, onChange }) => {
  const { metric, measured, tolerance, code_tolerance, info } = row;
  if (measured && measured.kind !== 'number') return <span className={styles.muted}>–</span>;
  const usual = usual_change_text(measured?.usual_change, info);
  // 0.05 of a metric shown as a percentage is 5 points
  const in_unit = typeof tolerance === 'number' && tolerance_text(info);
  return <>
    {onChange
      ? <InputGroup
        size="small" className={styles.tolerance} aria-label={`Tolerance of ${metric}`}
        placeholder={code_tolerance === null ? 'none' : `${code_tolerance} (the code)`}
        value={text ?? ''} onChange={e => onChange(e.target.value)}
        intent={invalid ? Intent.DANGER : undefined} aria-invalid={invalid}
      />
      : tolerance === undefined ? <span className={styles.muted}>–</span> : tolerance_text(info)}
    {onChange && in_unit && in_unit !== String(tolerance) && <span className={styles.hint}>± {in_unit}</span>}
    {usual && <span className={styles.hint} title={`The median of its last ${measured.usual_change.changes} changes between commits of the reference branch, real changes included`}>moves by {usual}</span>}
  </>;
};

// The star, the rank, and for owners what moves the metric: dragged, or with the arrow keys
const Star = ({ row, can_manage, toggle, move }) => {
  const { metric, rank } = row;
  if (!can_manage) return rank === null ? null : <span title="Key metric">★ <span className={styles.rank}>{rank + 1}</span></span>;
  const onKeyDown = e => {
    if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
    e.preventDefault();
    move(rank + (e.key === 'ArrowUp' ? -1 : 1));
  };
  return <>
    <Button variant="minimal" size="small" icon={rank === null ? "star-empty" : "star"} aria-pressed={rank !== null} aria-label={`Key metric: ${metric}`} onClick={toggle}/>
    {rank !== null && <>
      <span className={styles.rank}>{rank + 1}</span>
      <Button variant="minimal" size="small" icon="drag-handle-vertical" aria-label={`Move ${metric}`} title="Drag, or press ↑ ↓" onKeyDown={onKeyDown}/>
    </>}
  </>;
};

const Row = ({ row, can_manage, onAddRule, toggle, move, setDirection, tolerance_typed, tolerance_invalid, setTolerance, drag }) => {
  const { metric, info, measured, rules, problems, rank, direction } = row;
  const latest = latest_text(measured, info);
  const draggable = can_manage && rank !== null;
  return <tr
    className={draggable && drag.over === rank && drag.metric !== metric ? styles.over : undefined}
    draggable={draggable}
    onDragStart={draggable ? e => { e.dataTransfer?.setData?.('text/plain', metric); drag.start(metric); } : undefined}
    onDragOver={draggable && drag.metric ? e => { e.preventDefault(); drag.enter(rank); } : undefined}
    onDrop={draggable && drag.metric ? e => { e.preventDefault(); drag.drop(rank); } : undefined}
    onDragEnd={draggable ? drag.end : undefined}
  >
    <td className={styles.star}><Star {...{ row, can_manage, toggle, move }}/></td>
    <th scope="row" className={styles.metric}>
      <span title={info.description}>{info.label}</span>
      {info.label !== metric && <> <code className={styles.muted}>{metric}</code></>}
      {problems.map(problem => <span key={problem} className={styles.problem}>{problem}</span>)}
    </th>
    <td><Direction row={row} onChange={can_manage ? setDirection : undefined}/></td>
    <td><Tolerance row={row} text={tolerance_typed} invalid={tolerance_invalid} onChange={can_manage ? setTolerance : undefined}/></td>
    <td>
      {latest === null ? <span className={styles.muted}>–</span> : <>
        {latest}{' '}
        <span className={styles.muted}>
          {measured.kind === 'number' && measured.runs > 1 && `${measured.aggregation === 'sum' ? 'in total' : measured.aggregation}, `}{runs_text(measured.runs)}
        </span>
      </>}
    </td>
    <td>
      {typeof info.target === 'number'
        ? <>{direction === true ? '≤ ' : direction === false ? '≥ ' : ''}{format_metric(info.target, info)}{info.target_passfail && <span className={styles.muted}>, pass/fail</span>}</>
        : <span className={styles.muted}>–</span>}
    </td>
    <td>
      <ul className={styles.rules}>
        {rules.map((rule, index) => <li key={index}>{blocks_text(rule, info)}{rule.source === 'yaml' && <span className={styles.muted}> (qaboard.yaml)</span>}</li>)}
      </ul>
      {can_manage
        ? <Button variant="minimal" size="small" icon="plus" text={rules.length === 0 ? "Add a rule" : undefined} aria-label={`Add a gate rule on ${metric}`} onClick={() => onAddRule(metric)}/>
        : rules.length === 0 && <span className={styles.muted}>–</span>}
    </td>
  </tr>;
};


const MetricsEditor = ({ project, settings, recap, onAddRule }) => {
  const queryClient = useQueryClient();
  const { can_manage, metrics, gate, reference } = settings;
  const saved = form_from_metrics(metrics);
  const [form, setForm] = useState(saved);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const [filter, setFilter] = useState('');
  const [all_shown, setAllShown] = useState(false);
  const [dragged, setDragged] = useState({ metric: null, over: null });
  // another owner saved them: a form nobody touched follows, like the gate's rules
  const [base, setBase] = useState(metrics);
  if (!same(base, metrics)) {
    setBase(metrics);
    if (same(form, form_from_metrics(base))) setForm(saved);
  }
  const changed = !same(form, saved);
  useUnsavedWarning(changed);
  const { default_key } = recap;
  const rows = quality_rows({ recap, form, gate, reference });
  const invalid = rows.some(row => is_tolerance_invalid(row, form, saved));

  const submit = event => {
    event.preventDefault();
    if (!changed || invalid || saving) return;
    setSaving(true);
    setError(null);
    saveMetrics(queryClient, project, metrics_from_form(form))
      .then(answer => {
        setForm(form_from_metrics(answer.metrics));
        toaster.show({ message: "Saved the project's metrics", intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });
      })
      .catch(e => setError(errorMessage(e)))
      .finally(() => setSaving(false));
  };

  const query = filter.trim().toLowerCase();
  const matching = rows.filter(({ metric, info }) => `${metric} ${info.label}`.toLowerCase().includes(query));
  // what's chosen, required or wrong always shows
  const matters = row => row.rank !== null || row.rules.length > 0 || row.problems.length > 0;
  const first = new Set(matching.filter(matters));
  for (const row of matching) if (first.size < max_rows) first.add(row);
  const shown = all_shown || query !== '' ? matching : matching.filter(row => first.has(row));

  const drag = {
    ...dragged,
    start: metric => setDragged({ metric, over: null }),
    enter: rank => dragged.over !== rank && setDragged({ ...dragged, over: rank }),
    drop: rank => { setForm(move_star(form, default_key, dragged.metric, rank)); setDragged({ metric: null, over: null }); },
    end: () => setDragged({ metric: null, over: null }),
  };

  if (rows.length === 0) return null;
  return <form onSubmit={submit} aria-label="Metrics">
    {rows.length > max_rows && <InputGroup
      type="search" leftIcon="filter" placeholder="Filter the metrics" aria-label="Filter the metrics"
      value={filter} onChange={e => setFilter(e.target.value)} style={{ maxWidth: 280, marginBottom: 8 }}
    />}
    <div className={styles.scroll}>
      <HTMLTable compact className={styles.table} aria-label="Metrics">
        <thead>
          <tr>
            <th scope="col">Key</th><th scope="col">Metric</th><th scope="col">Better</th><th scope="col">Tolerance</th>
            <th scope="col">{recap.batch?.is_reference === false ? 'Latest' : <>Latest on {recap.branch}</>}</th>
            <th scope="col">Target</th><th scope="col">Blocks a change</th>
          </tr>
        </thead>
        <tbody>
          {shown.map(row => <Row
            key={row.metric}
            {...{ row, can_manage, onAddRule, drag }}
            toggle={() => setForm(toggle_star(form, default_key, row.metric))}
            move={index => setForm(move_star(form, default_key, row.metric, index))}
            tolerance_typed={form.tolerances[row.metric]}
            tolerance_invalid={is_tolerance_invalid(row, form, saved)}
            setTolerance={text => setForm(set_tolerance(form, row.metric, text))}
            setDirection={direction => setForm(set_direction(form, row.metric, direction))}
          />)}
        </tbody>
      </HTMLTable>
    </div>
    {shown.length < matching.length && <Button variant="minimal" icon="chevron-down" text={`Show all ${matching.length} metrics`} onClick={() => setAllShown(true)}/>}
    {recap.total > recap.metrics.length && <p className={`${Classes.TEXT_MUTED} qa-note`}>The runs have {recap.total} metrics: these are the first {recap.metrics.length}.</p>}
    <p className={`${Classes.TEXT_MUTED} qa-note`}>
      <ChosenBy {...{ form, default_key, can_manage }}/>{' '}
      {form.key && can_manage && <Button variant="minimal" size="small" text={default_key.source === 'automatic' ? "Let QA-Board choose" : `Use the ${default_key.source === 'code' ? "code's" : "metrics file's"} choice`} onClick={() => setForm({ ...form, key: null })}/>}
    </p>
    <Switch
      checked={form.count_failed_runs}
      disabled={!can_manage}
      onChange={e => setForm({ ...form, count_failed_runs: e.currentTarget.checked })}
      label="Count failed runs, with the metrics they returned before they failed"
      style={{ margin: '12px 0 0' }}
    />
    <p className={`${Classes.TEXT_MUTED} qa-note`}>Otherwise comparisons, and the gate's rules on all the runs, leave them out.</p>
    {error && <Callout intent={Intent.DANGER} role="alert" compact style={{ marginTop: 12, maxWidth: 720 }}>{error}</Callout>}
    {can_manage && <div className={styles.actions}>
      <Button type="submit" intent={Intent.PRIMARY} text="Save the metrics" loading={saving} disabled={!changed || invalid}/>
      <Button text="Undo" disabled={saving || !changed} onClick={() => { setForm(saved); setError(null); }}/>
    </div>}
  </form>;
};


// settings: projectSettingsQuery's. onAddRule(metric): starts a project rule on it
export const ProjectMetrics = ({ settings, onAddRule }) => {
  const { project } = settings;
  const { docs_root } = useSiteConfig();
  const { data: recap, isPending, error, refetch } = useQuery(projectMetricsQuery(project));
  return <section aria-label="Metrics">
    <Heading look={4}>Metrics</Heading>
    <p className="qa-muted-line">
      Key metrics come first on every page, and decide whether a run regressed. Changes within a metric's tolerance are neither better nor worse.{' '}
      <a href={`${docs_root}docs/user-guide/project-gate#metrics`} target="_blank" rel="noopener noreferrer">Learn more</a>
    </p>
    {isPending ? <Loading label="Loading the metrics"/>
      : !recap ? <QueryError error={error} refetch={refetch} what="the metrics"/>
      : <>
        <Source project={project} recap={recap}/>
        <MetricsEditor key={project} {...{ project, settings, recap, onAddRule }}/>
      </>}
  </section>;
};
