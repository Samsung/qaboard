import React, { memo, useEffect, useMemo, useState } from "react";
import styled from "styled-components";
import { useInView } from "react-intersection-observer";
import { Button, Classes, Collapse, Colors, HTMLSelect, Icon, SegmentedControl, Tag } from "@blueprintjs/core";

import { ConfigurationsTags, PlatformTag, RunBadges, RunMenuButton, runName } from "../tags";
import { StatusTag } from "../StatusTag";
import { configurationSummary, distinctSummary } from "../../configurations/tokens";
import { RunName } from "../runNames";
import { LogDiff } from "./LogDiff";
import { LogViewer } from "./LogViewer";
import { LsfReport, LsfTag } from "./LsfReport";
import { fetchLsfReport, lsfKilled } from "./lsf";
import { fileExists } from "./fetchRange";
import { DirectoryActions } from "./DirectoryActions";
import { runTime } from "../RunInfoMenu";
import { attemptLogs } from "../../utils/attempts";
import { resourcesDetails, resourcesText } from "../../utils/resources";
import { OutputViewer } from "../../viewers/OutputViewer";
import { Heading } from "../headings";
import { useSides } from "../../hooks";
import { run_status } from "../../runStatus";
import { file_url } from "../../utils/paths";
import { side_runs, side_warning } from "../../comparison/sides";


// A list of runs, each with its logs
export const RunList = styled.div`
  border: 1px solid ${Colors.LIGHT_GRAY1};
  border-radius: 4px;
  background: ${Colors.WHITE};
  .${Classes.DARK} & {
    border-color: ${Colors.DARK_GRAY5};
    background: ${Colors.DARK_GRAY2};
  }
  & > * + * {
    border-top: 1px solid ${Colors.LIGHT_GRAY2};
    .${Classes.DARK} & {
      border-top-color: ${Colors.DARK_GRAY5};
    }
  }
`

// One line, whatever the run: lists don't move when runs load, and stay as wide as the page
export const Header = styled.div`
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  /* long names and configurations are truncated, they don't make the page wider */
  contain: inline-size;
  min-height: 38px;
  padding: 3px 6px 3px 4px;
  cursor: pointer;
  background: ${props => props.$expanded ? Colors.LIGHT_GRAY5 : 'transparent'};
  border-left: 3px solid ${props => props.$failed ? Colors.RED3 : 'transparent'};
  &:hover {
    background: ${Colors.LIGHT_GRAY5};
  }
  .${Classes.DARK} & {
    background: ${props => props.$expanded ? Colors.DARK_GRAY3 : 'transparent'};
    &:hover {
      background: ${Colors.DARK_GRAY3};
    }
  }
  & > .${Classes.BUTTON}, & > .${Classes.TAG}, & > .${Classes.POPOVER_TARGET}:not(.run-name-target) {
    flex: none;
  }
  .${Classes.HEADING} {
    flex: 1 1 auto;
    min-width: 0;
    margin: 0;
    font-weight: 500;
    overflow-wrap: anywhere;
  }
  .run-name-target {
    flex: 0 1 auto;
    min-width: 0;
    max-width: ${props => props.$summary ? '65%' : 'none'};
    font-weight: 500;
  }
  .summary {
    flex: 1 1 0;
    min-width: 0;
    font-size: 12px;
  }
  .run-name-target, .summary {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .actions {
    display: flex;
    flex: none;
    align-items: center;
    margin-left: auto;
    white-space: nowrap;
  }
`

export const Content = styled.div`
  padding: 10px 12px 12px 12px;
  border-left: 3px solid ${props => props.$failed ? Colors.RED3 : 'transparent'};
`

const Details = styled.div`
  contain: inline-size;
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px 0;
  margin-bottom: 8px;
  max-width: 1400px;
  font-size: 12px;
  .dot {
    margin: 0 6px;
  }
  .input {
    overflow-wrap: anywhere;
  }
`

// Don't toggle the logs when users click links, buttons, tags... Clicking the run's name does: hovering it shows what we know about the run
export const INTERACTIVE = `a, button, input, [role="button"], .${Classes.POPOVER_TARGET}:not(.run-name-target)`

// how the run is configured, as one line of text
export { configurationSummary }


// the input's full path, in its database
const input_path = output => output.test_input_database
  ? `${output.test_input_database.replace(/\/+$/, '')}/${output.test_input_path}`
  : output.test_input_path

// The samples of what the run used (qaboard/system_metrics.py): what `qa run` and start_run() write
const SYSTEM_METRICS_FILE = 'system.series.json'

// One quiet line above the logs: the full input path when the name doesn't say it, how long the run took, what it
// used of its machine (`onPlot`: shows or hides the plots of it). The configuration as tags (to copy it) only when
// asked: the row already says how this run differs from the others.
const RunDetails = ({ output, plotted, onPlot }) => {
  const [show_configuration, setShowConfiguration] = useState(false)
  const has_configurations = (output.configurations ?? []).length > 0 || Object.keys(output.extra_parameters ?? {}).length > 0
  const has_badges = (output.params?.badges ?? []).length > 0
  const path = input_path(output)
  // the name is the input path, maybe with the batch and database: we don't repeat it
  const name = runName(output)
  const plain = path?.replace(/^\.\//, '')
  const show_path = !!plain && name !== plain && !name.endsWith(` › ${plain}`)
  const runtime = runTime(output)
  // what it used of its machine
  const resources = resourcesText(output)
  const parts = [
    show_path && <span key="input" className="input" title="Input path">{path}</span>,
    !!runtime && <span key="runtime" title="Compute time">{runtime}</span>,
    !!resources && <span key="resources" title={resourcesDetails(output)}>{resources}</span>,
  ].filter(Boolean)
  return <>
    <Details className={Classes.TEXT_MUTED}>
      {parts.map((part, index) => <React.Fragment key={index}>{index > 0 && <span className="dot">·</span>}{part}</React.Fragment>)}
      {!!resources && !!output.output_dir_url && <Button size="small" variant="minimal" icon="timeline-line-chart" active={plotted} onClick={onPlot}
        aria-expanded={plotted} style={{ marginLeft: 6 }}>{plotted ? 'Hide the plots' : 'Plot'}</Button>}
      {has_configurations && <Button size="small" variant="minimal" icon={show_configuration ? "chevron-down" : "chevron-right"}
        aria-expanded={show_configuration} onClick={() => setShowConfiguration(!show_configuration)} style={{ marginLeft: parts.length ? 6 : 0 }}>
        Configuration
      </Button>}
      {has_badges && <RunBadges output={output} />}
    </Details>
    {has_configurations && show_configuration && <Details>
      <PlatformTag platform={output.platform} />
      <ConfigurationsTags configurations={output.configurations ?? []} tuning={output.extra_parameters} collapse={false} />
    </Details>}
  </>
}


// Logs of some runners, next to log.txt: Dask's (log.dask.txt), the run's output from its Kubernetes pod (log.k8s.txt),
// and why its pod, or the --no-wait driver's, is pending (log.pending.txt)
const OTHER_LOGS = ['log.dask.txt', 'log.k8s.txt', 'log.pending.txt']


// Why a finished run has no log
const emptyHints = output => ({
  "log.txt": output.deleted ? "The run's output files were deleted." : "The run may have failed before it started, or its files were deleted.",
  "log.lsf.txt": "Only runs on LSF have it.",
  ...Object.fromEntries(attemptLogs(output).map(({ name }) => [name, "This attempt's log was deleted with the run's files."])),
})


// The log files of a run: { lsf: its LSF report, files: [{ name, url }] }. We look for them when the run is `expanded`, and
// for why LSF ended it as soon as it's on screen (`in_view`) if it failed.
const useRunLogFiles = (output, { expanded, in_view = false }) => {
  const [lsf, setLsf] = useState({ status: 'unknown', report: null })
  // pending runs look again for log.lsf.txt: each look has a new number
  const [lsf_look, setLsfLook] = useState(0)
  const [other_logs, setOtherLogs] = useState([])
  const base = output.output_dir_url
  const is_pending = !!output.is_pending

  // Is there a log.lsf.txt? For failed runs, what does LSF's report say?
  // We don't care about LSF's report for runs that didn't fail: lists can have 100s of them.
  const is_failed = !!output.is_failed && !is_pending
  const wants_lsf = !!base && (expanded || (in_view && is_failed))
  useEffect(() => {
    if (!wants_lsf) return
    const controller = new AbortController()
    const url = `${base}/log.lsf.txt`
    const check = is_failed
      ? fetchLsfReport(url, { signal: controller.signal }).then(report => ({ status: 'present', report }))
      : fileExists(url, { signal: controller.signal }).then(exists => ({ status: exists ? 'present' : 'missing', report: null }))
    check
      .then(setLsf)
      .catch(error => {
        if (!controller.signal.aborted)
          setLsf(lsf => error.status === 404 ? { status: 'missing', report: null } : lsf)
      })
    return () => controller.abort()
  }, [wants_lsf, base, is_failed, lsf_look])

  // LSF jobs create log.lsf.txt when they start: we look again 10s after each look that didn't find it
  useEffect(() => {
    if (!expanded || !is_pending || lsf.status !== 'missing') return
    const timer = setTimeout(() => setLsfLook(look => look + 1), 10000)
    return () => clearTimeout(timer)
  }, [expanded, is_pending, lsf])

  // The dask and kubernetes runners save logs too
  useEffect(() => {
    if (!expanded || !base) return
    const controller = new AbortController()
    Promise.all(OTHER_LOGS.map(name => fileExists(file_url(base, name), { signal: controller.signal }).catch(() => false)))
      .then(exists => { if (!controller.signal.aborted) setOtherLogs(OTHER_LOGS.filter((_, index) => exists[index])) })
    return () => controller.abort()
  }, [expanded, base])

  const files = [
    { name: 'log.txt', url: `${base}/log.txt` },
    ...(lsf.status === 'present' ? [{ name: 'log.lsf.txt', url: `${base}/log.lsf.txt` }] : []),
    ...other_logs.map(name => ({ name, url: file_url(base, name) })),
    // the run was done again: the logs of its earlier attempts, the latest first
    ...attemptLogs(output).map(({ name }) => ({ name, url: file_url(base, name) })),
  ]
  return { lsf, files }
}


// What an expanded run shows: why LSF killed it, what it used, its logs
const RunLogsContent = ({ output, lsf, files, file, onFileChange }) => {
  const [plotted, setPlotted] = useState(false)
  return <>
    {lsfKilled(lsf.report) && <LsfReport report={lsf.report} />}
    {output.output_type !== "batch" && <RunDetails output={output} plotted={plotted} onPlot={() => setPlotted(!plotted)} />}
    {plotted && <OutputViewer output_new={output} path={SYSTEM_METRICS_FILE} type="series" />}
    <LogViewer
      files={files}
      file={file}
      onFileChange={onFileChange}
      live={!!output.is_pending}
      emptyHint={emptyHints(output)}
    />
  </>
}

// The same for the run of a reference: we look for its logs only when people open it
const ReferenceLogsContent = ({ output, ...props }) => {
  const logs = useRunLogFiles(output, { expanded: true })
  return <RunLogsContent output={output} {...logs} {...props} />
}

// A run's logs alone, where it is already open: the Runs page's panel
export const RunLogsPane = ({ output }) => {
  const [file, setFile] = useState('log.txt')
  return <ReferenceLogsContent output={output} file={file} onFileChange={setFile} />
}

const RunLogsDiff = ({ side, new_side, files, ...props }) => {
  const reference_logs = useRunLogFiles(side.output, { expanded: true })
  const as_side = ({ label, color, output }) => ({ label, color: color.css, url: output.output_dir_url, live: !!output.is_pending })
  return <LogDiff
    reference={as_side(side)}
    current={as_side(new_side)}
    files={[...new Set([...files, ...reference_logs.files].map(({ name }) => name))]}
    {...props}
  />
}


const SidesBar = styled.div`
  /* several references on a phone */
  .${Classes.SEGMENTED_CONTROL} { flex-wrap: wrap; max-width: 100%; }
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  margin-bottom: 8px;
`
// More results than this: a select instead of buttons
const MAX_SIDE_BUTTONS = 5

/**
 * The logs of an expanded run: the new run's, and one click away, those of the references shown on the page, or their
 * differences. We always open on the new run's: that's what people come for.
 */
const ComparedLogs = ({ output, output_ref, logs, file, onFileChange }) => {
  const sides = useSides()
  // the id of a side: r / shift r and people's ticks change which references are shown
  const [selected, setSelected] = useState('new')
  const [diff, setDiff] = useState(false)
  const content = <RunLogsContent output={output} {...logs} file={file} onFileChange={onFileChange} />
  // references without a run to compare are listed too, disabled: people see that they're still there
  const runs = sides ? side_runs(sides, output, output_ref) : []
  const new_side = runs.find(run => run.is_new)
  const references = runs.filter(run => !run.is_new)
  const has_logs = run => !!run.output?.output_dir_url && run.output.id !== output.id
  const available = references.filter(has_logs)
  if (!output.output_dir_url || references.length === 0) return content

  const default_reference = available.find(run => run.is_compared) ?? available[0]
  // the reference picked isn't shown anymore: the one compared takes its place
  const shown = selected === 'new' ? undefined : available.find(run => run.id === selected) ?? default_reference
  const show = id => {
    setSelected(id)
    if (id === 'new') setDiff(false)
  }
  const toggleDiff = () => {
    const next = !diff
    setDiff(next)
    setSelected(next ? (shown ?? default_reference).id : 'new')
  }
  const why_not = run => run.loading ? `Loading ${run.label}'s runs…`
    : run.output?.id === output.id ? `${run.label} has the same run`
    : `${run.label} has no run to compare with this one`
  const value = shown?.id ?? 'new'
  const warning = shown && side_warning(shown)
  const is_diff = diff && !!shown
  return <>
    <SidesBar>
      {runs.length > MAX_SIDE_BUTTONS
        ? <HTMLSelect
            minimal
            aria-label="Whose logs"
            value={value}
            onChange={event => show(event.target.value)}
            options={runs.map(run => ({ value: run.id, label: run.label, disabled: !run.is_new && !has_logs(run) }))}
          />
        : <SegmentedControl
            size="small"
            aria-label="Whose logs"
            value={value}
            onValueChange={show}
            options={runs.map(run => ({
              value: run.id,
              label: run.label,
              icon: <Icon icon="full-circle" size={8} style={{ color: run.color.css }}/>,
              disabled: !run.is_new && !has_logs(run),
              title: run.is_new || has_logs(run) ? `${run.label}'s logs` : why_not(run),
            }))}
          />}
      {!!default_reference && <Button size="small" variant="minimal" icon="comparison" active={is_diff} aria-pressed={is_diff} onClick={toggleDiff}>
        Diff with {(shown ?? default_reference).label}
      </Button>}
      {!!shown && <>
        {/* quiet when it went fine */}
        {run_status(shown.output) !== 'succeeded' && <StatusTag output={shown.output} />}
        {!!warning && <Tag minimal intent="warning" title={`${shown.label}'s run isn't exactly the same as this one`}>{warning}</Tag>}
        <DirectoryActions url={shown.output.output_dir_url} what={`the output directory of ${shown.label}'s run`} />
      </>}
    </SidesBar>
    {is_diff
      ? <RunLogsDiff key={shown.output.id} side={shown} new_side={new_side} files={logs.files} file={file} onFileChange={onFileChange} />
      : shown
      ? <ReferenceLogsContent key={shown.output.id} output={shown.output} file={file} onFileChange={onFileChange} />
      : content}
  </>
}


/**
 * One run, and when expanded, its logs. `onToggle(id)` expands or collapses it.
 * Failed runs show why LSF ended them as soon as they're on screen.
 * Lists can have 100s of runs: keep props stable, so that toggling a run doesn't render the others,
 * and keep the header light: plain text, the same as soon as it renders.
 */
// `shared`: what the runs listed share (shared_configuration): the row shows the rest
// `output_ref`: its run in the reference compared
export const RunLogs = memo(function RunLogs({ id, output, output_ref, project, commit, expanded, onToggle, title, shared = null }) {
  const { ref, inView } = useInView({ triggerOnce: true, rootMargin: '300px 0px' })
  const [file, setFile] = useState('log.txt')
  const base = output.output_dir_url
  const is_batch = output.output_type === "batch"
  const summary = useMemo(() => is_batch ? '' : distinctSummary(output, shared), [is_batch, output, shared])
  const logs = useRunLogFiles(output, { expanded, in_view: inView })
  const { lsf } = logs

  const toggle = event => {
    if (event?.target?.closest?.(INTERACTIVE)) return
    onToggle(id)
  }
  const showLsfLog = () => {
    setFile('log.lsf.txt')
    if (!expanded) onToggle(id)
  }

  return <div ref={ref}>
    <Header onClick={toggle} $expanded={expanded} $failed={!!output.is_failed} $summary={!!summary}>
      <Button
        size="small"
        variant="minimal"
        icon={expanded ? "chevron-down" : "chevron-right"}
        aria-label={expanded ? "Hide the logs" : "Show the logs"}
        aria-expanded={expanded}
        onClick={() => onToggle(id)}
      />
      {!is_batch && <StatusTag output={output} />}
      {title
        ? <Heading look={5}>{title}</Heading>
        : <RunName output={output} project={project} commit={commit} />
      }
      <LsfTag report={lsf.report} onClick={showLsfLog} />
      {summary
        ? <span className={`summary ${Classes.TEXT_MUTED}`} title={summary}>{summary}</span>
        : <span className="summary" />}
      <span className="actions">
        {/* the batch's section has them */}
        {!!base && !is_batch && <DirectoryActions url={base} />}
        {!is_batch && !!output.id && <RunMenuButton output={output} project={project} commit={commit} />}
      </span>
    </Header>
    <Collapse isOpen={expanded} transitionDuration={150}>
      <Content $failed={!!output.is_failed}>
        {is_batch
          ? <RunLogsContent output={output} {...logs} file={file} onFileChange={setFile} />
          : <ComparedLogs output={output} output_ref={output_ref} logs={logs} file={file} onFileChange={setFile} />}
      </Content>
    </Collapse>
  </div>
})
