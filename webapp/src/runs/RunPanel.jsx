// A run of the Runs page, opened in place: the same card as on its commit's page, with its metrics, its series and
// visualizations with every viewer, its files and logs. "Compare with…" picks another run as its reference: two runs
// as new and reference, whatever their commits. From there, the run's commit page has the rest.
import { useCallback, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { AnchorButton, Button, Classes, Drawer, Icon, MenuItem, Spinner, Tab, Tabs, Tag, Tooltip } from "@blueprintjs/core";
import { Select } from "@blueprintjs/select";

import { Link, history } from "../routing/router";
import { commitSummaryQuery } from "../api/queries";
import { compute_config } from "../selectors/batches";
import { controls_defaults } from "../viewers/controls";
import { OutputCard } from "../viewers/OutputCard";
import { StatusTag } from "../components/StatusTag";
import { missed_reason_text } from "../attention/text";
import { missed_of, misses_targets } from "../metrics/missed";
import { SectionErrorBoundary } from "../components/ErrorFallback";
import { copyLink } from "../utils/clipboard";
import { side_color } from "../design/sideColors";
import { commit_page_url, duration_seconds, format_duration, run_code, started } from "./table";
import { CodeChanges, has_code_changes } from "../components/LocalChanges/CodeChanges";
import { LocalChangesDialogLoader } from "../components/LocalChanges/LocalChangesTag";
import { changes_sentence, local_changes_of, unpushed_text } from "../components/LocalChanges/localChanges";
import { usePrefsStore } from "../stores/prefs";
import { absolute } from "./format";
import { file_url } from "../utils/paths";
import { RunConfiguration, RunFiles, RunLinks, useRunFiles, useRunLinks } from "./RunDetails";
import { RunNamesHelp } from "./help";
import { RunLogsPane } from "../components/logs/RunLogs";
import { run_status, why_failed } from "./runStatus";
import { useUser } from "../hooks/server";
import { commit_message, is_placeholder_commit, placeholder_hint, placeholder_title } from "../utils/commits";
import { formatBytes } from "../storage/format";
import { Callout } from "../components/headings";
import { NonIdealState } from "../components/states";


const renderRun = labels => (run, { handleClick, handleFocus, modifiers, ref }) => {
  if (!modifiers.matchesPredicate) return null;
  return <MenuItem
    key={run.id}
    ref={ref}
    roleStructure="listoption"
    active={modifiers.active}
    text={labels[run.id]}
    label={`${run.batch?.experiment ?? ''} · ${run.commit?.id?.slice(0, 7) ?? ''}`}
    onClick={handleClick}
    onFocus={handleFocus}
  />;
};

// The run it is compared with: any other run of the table
const CompareWith = ({ runs, run, compare, labels, onCompare }) => {
  const others = runs.filter(r => r.id !== run.id);
  if (compare) return <Tag large minimal interactive={false} onRemove={() => onCompare(null)} icon="comparison" title="Compared with this run: its series dashed, its images next to this run's">
    vs {labels[compare.id] ?? `run ${compare.id}`}
  </Tag>;
  return <Select
    items={others}
    itemRenderer={renderRun(labels)}
    itemPredicate={(query, item) => `${labels[item.id]} ${item.batch?.experiment} ${item.commit?.id}`.toLowerCase().includes(query.toLowerCase())}
    onItemSelect={item => onCompare(item.id)}
    noResults={<MenuItem disabled roleStructure="listoption" text="No other run in the table"/>}
    popoverProps={{ minimal: true, placement: 'bottom-start' }}
    inputProps={{ placeholder: 'Filter the runs…' }}
  >
    <Button icon="comparison" text="Compare with…" disabled={others.length === 0} title="Pick another run of the table as the reference: two runs side by side, with every viewer"/>
  </Select>;
};

// The run's code, when it isn't its commit's, or when the run it is compared with ran something else
const limits = { max_files: 3, per_file: 12, lines: 24 };
const RunCode = ({ run, compare, labels }) => {
  const folded = usePrefsStore(prefs => !!prefs.codeFolded);
  const setFolded = usePrefsStore(prefs => prefs.setCodeFolded);
  const [open, setOpen] = useState(false);
  const changes = local_changes_of(run);
  const code = run_code(run);
  const compared = compare ? run_code(compare) : null;
  const same = !!compared && code.key !== null && code.key === compared.key;
  const shows_code = has_code_changes(run, compare);
  if (code.dirty !== true && !compared && !unpushed_text(changes)) return null;
  const names = { reference: compare ? labels?.[compare.id] ?? `run ${compare.id}` : 'the reference', new: labels?.[run.id] ?? 'this run' };
  const says = [
    code.dirty === true ? (changes ? `Uncommitted changes: ${changes_sentence(changes)}` : 'Changes that are not in the commit, not recorded') : code.dirty === false ? 'As committed' : "Unknown: it didn't record whether it had changes",
    unpushed_text(changes),
    same && `the same as ${names.reference}`,
    compared && !same && !shows_code && run.commit?.id !== compare.commit?.id && 'another commit',
  ].filter(Boolean).join(' · ');
  return <>
    <dt className={Classes.TEXT_MUTED}>Code</dt>
    <dd style={{ margin: 0, minWidth: 0 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '0 8px', marginBottom: shows_code && !folded ? 4 : 0 }}>
        <span>{says}</span>
        {shows_code && <Button size="small" variant="minimal" icon={folded ? 'chevron-right' : 'chevron-down'} aria-expanded={!folded} text={folded ? 'Show the code' : 'Hide the code'} onClick={() => setFolded(!folded)}/>}
        {changes && (code.dirty === true || !!unpushed_text(changes)) && <Button size="small" variant="minimal" icon="eye-open" text="All the changes" title="Its files, its patch, and how to get this code" onClick={() => setOpen(true)}/>}
      </div>
      {shows_code && !folded && <SectionErrorBoundary><CodeChanges key={`${run.id} ${compare?.id}`} output={run} output_ref={compare} names={names} picked limits={limits}/></SectionErrorBoundary>}
      <LocalChangesDialogLoader isOpen={open} onClose={() => setOpen(false)} output={run} output_ref={compare} names={names}/>
    </dd>
  </>;
};

export const RunPanel = ({ project, project_data, run, compare, runs, labels, onClose, onCompare }) => {
  // the run's configuration (qaboard.yaml's visualizations, metrics) is its commit's, or its batch's
  const { data: commit, isPending, error } = useQuery({ ...commitSummaryQuery({ project, id: run?.commit?.id }), enabled: !!run?.commit?.id });
  const batch = commit?.batches?.[run?.batch?.label];
  const config = useMemo(() => compute_config({ new_batch: batch, new_commit: commit, project_data }), [batch, commit, project_data]);
  // the view options: this panel's own, like History's previews
  const [controls, setControls] = useState(() => controls_defaults(config.config, ''));
  const [controls_for, setControlsFor] = useState(config.config);
  if (controls_for !== config.config) {
    setControlsFor(config.config);
    setControls(controls_defaults(config.config, ''));
  }
  const labels_card = useMemo(() => ({
    new: labels?.[run?.id] ?? 'this run',
    reference: compare ? (labels?.[compare.id] ?? `run ${compare.id}`) : 'reference',
    colors: { new: side_color(0), reference: side_color(1) },
  }), [labels, run?.id, compare]);
  // the tab shown when a run opens: its results, or its logs when it failed, to see why. Not when people compare it: they want
  // both runs' curves
  const first_tab = run && !compare && run_status(run) === 'failed' ? 'logs' : 'results';
  const [tab, setTab] = useState(first_tab);
  const [tab_for, setTabFor] = useState(run?.id);
  if (tab_for !== run?.id) {
    setTabFor(run?.id);
    setTab(first_tab);
  }
  const open_logs = useCallback(() => setTab('logs'), []);
  const user = useUser();
  const { files } = useRunFiles(run);
  const links = useRunLinks({ run, commit, batch, project, project_data, user });
  if (!run) return null;

  const available_metrics = config.metrics?.available_metrics;
  const duration = duration_seconds(run);
  const link = `${window.location.origin}${window.location.pathname}${window.location.search}`;
  const title = <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
    <StatusTag output={run} available_metrics={available_metrics}/>
    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{labels?.[run.id] ?? `Run ${run.id}`}</span>
    <RunNamesHelp/>
    {run.is_running && <Tag minimal intent="primary">live</Tag>}
  </span>;

  return <Drawer isOpen onClose={onClose} title={title} icon="lab-test" size="min(1180px, 82%)" position="right" hasBackdrop={false} canOutsideClickClose={false} canEscapeKeyClose={false} style={{ overflow: 'auto' }}>
    <div className={Classes.DRAWER_BODY} style={{ padding: 16 }}>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, marginBottom: 12 }}>
        <CompareWith runs={runs} run={run} compare={compare} labels={labels} onCompare={onCompare}/>
        {/* a link: it opens in a new tab too */}
        <AnchorButton
          icon="git-commit" text="Open on the commit page" title="The run on its commit's page: every view, the reference bar, the batch's other runs"
          href={commit_page_url(project, run, compare)}
          onClick={event => {
            if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return;
            event.preventDefault();
            history.push(commit_page_url(project, run, compare));
          }}
        />
        <Tooltip content="Copy a link to this run, open in this page">
          <Button variant="minimal" icon="link" aria-label="Copy a link to this run" onClick={() => copyLink({ url: link, text: labels?.[run.id] ?? `run ${run.id}` }, { what: 'the link to the run' })}/>
        </Tooltip>
      </div>
      <dl style={{ display: 'grid', gridTemplateColumns: 'max-content minmax(0, 1fr)', gap: '4px 14px', margin: '0 0 12px', fontSize: 13 }}>
        {!!why_failed(run) && <><dt className={Classes.TEXT_MUTED}>Failed</dt>
          <dd style={{ margin: 0, color: 'var(--qa-text-danger)', whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{why_failed(run)}</dd></>}
        {misses_targets(run) && <><dt className={Classes.TEXT_MUTED}>Missed</dt>
          <dd style={{ margin: 0, color: 'var(--qa-text-warning)' }}>{missed_of(run).map(reason => missed_reason_text(reason, available_metrics)).join(' · ')}</dd></>}
        <dt className={Classes.TEXT_MUTED}>Experiment</dt><dd style={{ margin: 0 }}><code>{run.batch?.experiment}</code></dd>
        <dt className={Classes.TEXT_MUTED}>Commit</dt>
        {is_placeholder_commit(run.commit?.id)
          // runs outside git: no commit, no branch
          ? <dd style={{ margin: 0 }} title={placeholder_hint}>None, outside git · <Link to={commit_page_url(project, run)}>{placeholder_title(run.commit.id)}</Link></dd>
          : <dd style={{ margin: 0 }}>
          <Link to={commit_page_url(project, run)} className={Classes.MONOSPACE_TEXT}>{run.commit?.id?.slice(0, 8)}</Link>
          {run.commit?.branch && <> on <strong>{run.commit.branch}</strong></>}
          {!!commit_message(run.commit) && <span className={Classes.TEXT_MUTED}> · {commit_message(run.commit).split('\n')[0]}</span>}
        </dd>}
        <RunCode run={run} compare={compare} labels={labels} />
        <dt className={Classes.TEXT_MUTED}>Run by</dt>
        <dd style={{ margin: 0 }}>{run.batch?.user_name ?? '—'}, {absolute(started(run))}{duration !== null && <>, {run.is_running ? 'running for' : 'ran'} {format_duration(duration)}</>}</dd>
        {run.data?.sdk?.script && <><dt className={Classes.TEXT_MUTED}>Script</dt><dd style={{ margin: 0 }}><code>{run.data.sdk.script}</code></dd></>}
        {files?.checkpoints.length > 0 && <>
          <dt className={Classes.TEXT_MUTED}>Checkpoints</dt>
          <dd style={{ margin: 0, display: 'flex', flexWrap: 'wrap', gap: '2px 12px', alignItems: 'baseline' }}>
            {files.checkpoints.slice(0, 3).map(file => <a key={file.path} href={file_url(run.output_dir_url, file.path)} download={file.path.split('/').pop()} title={`Download ${file.path}`}>
              <Icon icon="download" size={12}/> <code>{file.path}</code> <span className={Classes.TEXT_MUTED}>{formatBytes(file.size)}</span>
            </a>)}
            <a href="#files" onClick={event => { event.preventDefault(); setTab('files'); }}>{files.checkpoints.length > 3 ? `all ${files.checkpoints.length}, and the other files` : 'all the files'}</a>
          </dd>
        </>}
      </dl>
      {compare && <Callout compact icon="comparison" style={{ marginBottom: 12 }}>
        Compared with <strong>{labels?.[compare.id]}</strong> ({compare.batch?.experiment}, {compare.commit?.id?.slice(0, 7)}): its series are dashed, its images next to this run's.
      </Callout>}
      <Tabs id="run-panel-tabs" selectedTabId={tab} onChange={setTab} renderActiveTabPanelOnly>
        <Tab disabled={false} id="results" title="Metrics and visualizations" panel={<div>
          {error && <NonIdealState icon="error" title="Could not load the run's commit" description="Its visualizations need the commit's configuration. Open it on the commit page."/>}
          {!error && isPending && <NonIdealState icon={<Spinner size={24}/>} title="Loading the run…"/>}
          {!error && !isPending && <SectionErrorBoundary>
            <OutputCard
              viewable
              project={project}
              commit={commit}
              config={config.config}
              metrics={config.metrics}
              output_new={run}
              output_ref={compare ?? undefined}
              controls={controls}
              onControlsChange={changes => setControls(controls => ({ ...controls, ...changes }))}
              labels={labels_card}
              onOpenLogs={open_logs}
              style={{ width: '100%' }}
            />
          </SectionErrorBoundary>}
        </div>}/>
        <Tab disabled={false} id="logs" title="Logs" panel={<SectionErrorBoundary><RunLogsPane key={run.id} output={run}/></SectionErrorBoundary>}/>
        <Tab disabled={false} id="files" title={<span>Files{files?.checkpoints.length > 0 && <Tag minimal round icon="cube" style={{ marginLeft: 6 }}>{files.checkpoints.length}</Tag>}</span>} panel={<RunFiles run={run} page_url={link}/>}/>
        <Tab disabled={false} id="configuration" title="Configuration" panel={<RunConfiguration run={run}/>}/>
        <Tab disabled={false} id="links" title={<span>Links{links.count > 0 && <Tag minimal round style={{ marginLeft: 6 }}>{links.count}</Tag>}</span>} panel={<RunLinks commit={commit} links={links}/>}/>
      </Tabs>
      <p className={Classes.TEXT_MUTED} style={{ marginTop: 12, fontSize: 12 }}>
        <Icon icon="info-sign" size={12}/> <kbd className={Classes.KEY}>Esc</kbd> closes the run, Back too. Its batch's other runs are on <Link to={commit_page_url(project, run)}>its commit's page</Link>.
      </p>
    </div>
  </Drawer>;
};

export default RunPanel;
