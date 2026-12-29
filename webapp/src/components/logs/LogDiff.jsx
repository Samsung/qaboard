// A run's log next to the same log of its run in a reference: the reference's on the left, the new one on the right.
import React, { useEffect, useMemo, useRef, useState } from "react";
import { Button, Classes, HTMLSelect, Icon, Intent, Spinner, Switch, Tag } from "@blueprintjs/core";

import { isPhone } from "../../sider/siderState";
import { MonacoDiffEditor, preloadMonaco } from "../MonacoEditor";
import { NonIdealState } from "../states";
import { formatBytes } from "./LogViewer";
import { hideTimestamps, plainLog } from "./logText";
import { useLogTail } from "./useLogTail";
import { file_url } from "../../utils/paths";


const LINE_HEIGHT = 18
const MAX_LINES = 40
const bar_style = { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '4px 10px', marginBottom: 6 }

const nb_lines = text => text.split('\n').length
// before Monaco says how high the diff is
const estimatedHeight = (before, after) => LINE_HEIGHT * Math.min(MAX_LINES, Math.max(nb_lines(before), nb_lines(after))) + 10
const fittedHeight = content_height => Math.max(4 * LINE_HEIGHT, Math.min(LINE_HEIGHT * MAX_LINES, content_height)) + 10

// The log of one side isn't there, or can't be read
const Unreadable = ({ log, side, file }) => {
  const is_missing = log.error?.status === 404
  return <NonIdealState
    icon={is_missing ? "document" : "error"}
    iconSize={32}
    title={is_missing ? `No ${file} in ${side.label}'s run` : `Could not read ${side.label}'s ${file}`}
    description={is_missing ? "There is nothing to compare." : log.error?.message}
    action={is_missing ? undefined : <Button icon="refresh" text="Retry" onClick={log.reload}/>}
    layout="horizontal"
  />
}


/**
 * reference, current: the two runs, { label, color, url: their folder's, live: whether the run still writes it }.
 * files: the names of the logs people can compare, `file` the one shown.
 * Lines that only differ by the time they were written aren't differences, unless people ask.
 */
export const LogDiff = ({ reference, current, files, file: asked_file, onFileChange }) => {
  const file = files.includes(asked_file) ? asked_file : files[0]
  const before = useLogTail(file_url(reference.url, file), { live: reference.live })
  const after = useLogTail(file_url(current.url, file), { live: current.live })
  const [ignore_times, setIgnoreTimes] = useState(true)
  // on phones, a side is a few words wide
  const [side_by_side, setSideBySide] = useState(() => !isPhone())
  const [content_height, setContentHeight] = useState(null)
  const editor = useRef(null)
  useEffect(() => { preloadMonaco() }, [])

  const texts = useMemo(() => {
    const plain = { before: plainLog(before.text), after: plainLog(after.text) }
    const timeless = { before: hideTimestamps(plain.before), after: hideTimestamps(plain.after) }
    return { plain, timeless, has_times: timeless.before !== plain.before || timeless.after !== plain.after }
  }, [before.text, after.text])
  const shown = ignore_times ? texts.timeless : texts.plain
  const same = shown.before === shown.after

  const failed = [[before, reference], [after, current]].find(([log]) => log.status === 'error')
  const loading = before.status === 'loading' || after.status === 'loading'
  // while the whole files load, we still show the diff of their ends
  const first_load = loading && !before.text && !after.text
  const is_partial = !failed && !first_load && (before.start > 0 || after.start > 0)
  const compareAll = () => {
    before.loadAll()
    after.loadAll()
  }

  let content
  if (failed)
    content = <Unreadable log={failed[0]} side={failed[1]} file={file}/>
  else if (first_load)
    content = <Spinner size={20} aria-label="Loading the logs" style={{ justifyContent: 'flex-start', margin: '8px 0' }}/>
  else if (!same)
    content = <MonacoDiffEditor
      height={content_height === null ? estimatedHeight(shown.before, shown.after) : fittedHeight(content_height)}
      language="plaintext"
      original={shown.before}
      value={shown.after}
      options={{
        readOnly: true,
        renderSideBySide: side_by_side,
        // what the button says, even in narrow pages
        useInlineViewWhenSpaceIsLimited: false,
        hideUnchangedRegions: { enabled: true },
        scrollBeyondLastLine: false,
        minimap: { enabled: false },
        wordWrap: 'on',
        diffWordWrap: 'on',
        originalAriaLabel: `${file}, ${reference.label}`,
        modifiedAriaLabel: `${file}, ${current.label}`,
      }}
      editorDidMount={instance => {
        editor.current = instance
        const modified = instance.getModifiedEditor()
        const fit = () => setContentHeight(modified.getContentHeight())
        modified.onDidContentSizeChange(fit)
        fit()
      }}
    />

  const side = ({ label, color }) => <span><span aria-hidden style={{ color }}>●</span> {label}</span>
  return <div data-testid="log-diff">
    <div style={bar_style}>
      {files.length > 1
        ? <HTMLSelect minimal aria-label="Log file" value={file} onChange={event => onFileChange(event.target.value)} options={files}/>
        : <Tag minimal icon="document">{file}</Tag>}
      <span className={Classes.TEXT_MUTED}>{side(reference)} <Icon icon="arrow-right" size={12}/> {side(current)}</span>
      {!failed && !loading && same && <Tag minimal intent={Intent.SUCCESS} icon="tick">
        {texts.plain.before === texts.plain.after ? 'Same log' : 'Same log, except the times'}
      </Tag>}
      <span style={{ flex: 1 }}/>
      {!failed && texts.has_times && <Switch
        checked={ignore_times}
        onChange={event => setIgnoreTimes(event.currentTarget.checked)}
        label="Ignore timestamps"
        title="Lines that only differ by the time they were written aren't differences. Durations still count."
        style={{ margin: 0 }}
      />}
      {!failed && !first_load && !same && <>
        <Button size="small" variant="minimal" icon={side_by_side ? "comparison" : "align-justify"} onClick={() => setSideBySide(!side_by_side)}>
          {side_by_side ? 'Side by side' : 'Inline'}
        </Button>
        <Button size="small" variant="minimal" icon="double-chevron-right" onClick={() => editor.current?.goToDiff('next')}>Next diff</Button>
      </>}
    </div>
    {is_partial && <div style={bar_style} className={`${Classes.TEXT_MUTED} ${Classes.TEXT_SMALL}`}>
      Comparing only the end of these logs: they are {formatBytes(before.total)} and {formatBytes(after.total)}.
      <Button size="small" variant="minimal" intent={Intent.PRIMARY} loading={loading} onClick={compareAll}>Compare everything</Button>
    </div>}
    {content}
  </div>
}
