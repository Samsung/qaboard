// Users' HTML, SVG and XML files opened in a tab: nginx answers with this page at the file's URL rather than the file
// (QABOARD_FRAME_HTML, services/nginx/conf.d/qaboard-files.conf), so that they are never a page of their own on our
// host, e.g. a fake sign-in page. The file shows in a sandboxed frame, like in the run cards' HTML viewer, under a
// header that says it's a user's file, where it comes from, and where to report it.
import { useEffect, useState } from "react";
import { AnchorButton, Classes, Spinner, SpinnerSize } from "@blueprintjs/core";
import { DownloadIcon, FlagIcon, FolderOpenIcon, ShareIcon, ShieldIcon } from "@blueprintjs/icons";

import { HtmlFrame } from "../viewers/HtmlFrame";
import { fetchFile, fetchRun } from "./api";
import { baseName, downloadUrl, parentPath, reportUrl, urlFromPath } from "./logic";


// Beyond, XML files show their beginning: download them for the rest
const MAX_TEXT = 2_000_000

// What the header says: who sent it, to which project. `sent_by` is who sent the run with their token; `user` is
// who the run says it is
const Provenance = ({ run, appName }) => {
  const who = run?.sent_by ?? run?.user
  const warning = <> {appName} didn't write it: don't type passwords or personal details in it.</>
  if (!run?.project)
    return <>A file one of {appName}'s users stored on it.{warning}</>
  return <>
    A file uploaded to <strong>{run.project}</strong>
    {who && <> by <strong>{who}</strong>{!run.sent_by && <span className={Classes.TEXT_MUTED}> (unverified)</span>}</>}
    , hosted by {appName}.{warning}
  </>
}

export const UserFileHeader = ({ path, run, appName, report_url }) => {
  const fileUrl = new URL(urlFromPath(path), window.location.href).href
  const report = reportUrl(report_url, fileUrl)
  const folder = parentPath(path)
  return <section className="fb-usercontent" aria-label="About this file">
    <ShieldIcon className="fb-usercontent-icon" aria-hidden/>
    <span className="fb-usercontent-text" role="note"><Provenance run={run} appName={appName}/></span>
    <span className="fb-usercontent-actions">
      {run?.url && <AnchorButton size="small" variant="minimal" icon={<ShareIcon/>} text="Results" href={run.url}
        title="The run's results and logs in QA-Board"/>}
      {folder && <AnchorButton size="small" variant="minimal" icon={<FolderOpenIcon/>} text="Folder" href={urlFromPath(folder)}/>}
      <AnchorButton size="small" variant="minimal" icon={<DownloadIcon/>} text="Download" href={downloadUrl(path)}/>
      {report && <AnchorButton size="small" variant="minimal" intent="danger" icon={<FlagIcon/>} text="Report" href={report}
        target="_blank" rel="noopener noreferrer" title="Tell this server's admins about a file that shouldn't be here"/>}
    </span>
  </section>
}

const Content = ({ file, path, isolate }) => {
  const url = new URL(urlFromPath(path), window.location.href)
  const name = baseName(path)
  if (file.kind === 'html')
    return <HtmlFrame fill html={file.text ?? ''} base={new URL('./', url).href} title={name} isolate={isolate}
      style={{ flex: 1, width: '100%', minHeight: 0, background: '#fff' }}/>
  // as an image, an SVG can't run scripts or load anything
  if (file.kind === 'svg')
    return <div className="fb-file-image"><img src={url.pathname} alt={name}/></div>
  const text = file.text ?? ''
  return <div className="fb-file-text">
    {text.length > MAX_TEXT && <p className={Classes.TEXT_MUTED}>The first {MAX_TEXT.toLocaleString('en')} characters: download the file for the rest.</p>}
    <pre>{text.slice(0, MAX_TEXT)}</pre>
  </div>
}

// The page for a file: `fallback(error)` when it can't be read or isn't for this page
export function UserFile({ path, config, appName, fallback }) {
  const [state, setState] = useState({ status: 'loading', path })
  const [run, setRun] = useState(null)
  useEffect(() => {
    const controller = new AbortController()
    fetchFile(path, { signal: controller.signal })
      .then(file => setState({ status: 'ok', path, file }))
      .catch(error => { if (!controller.signal.aborted) setState({ status: 'error', path, error }) })
    fetchRun(path, { signal: controller.signal }).then(setRun).catch(() => {})
    return () => controller.abort()
  }, [path])
  const current = state.path === path ? state : { status: 'loading' }
  if (current.status === 'loading')
    return <div className="fb-loading"><Spinner size={SpinnerSize.SMALL}/></div>
  if (current.status === 'error' || !current.file.kind)
    return fallback(current.error ?? null)
  return <div className="fb-file">
    <UserFileHeader path={path} run={run} appName={appName} report_url={config.report_url}/>
    {/* the server frames them only when it sandboxes them (QABOARD_SANDBOX_HTML): their scripts run apart from us */}
    <Content file={current.file} path={path} isolate={config.sandbox_html ?? true}/>
  </div>
}

export default UserFile;
