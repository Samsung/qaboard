// An input full screen: the image viewer on its file (or the server's preview when browsers can't decode it), the
// viewers of runs' files for audio, video and text, a folder input's files one at a time, previous / next with the
// arrows, and the runs of the project that used it.
import { Fragment, Suspense, lazy, useCallback, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import styled from "styled-components";
import { AnchorButton, Button, Checkbox, Classes, Colors, Icon, Intent, Overlay2, SegmentedControl, Spinner, Tag } from "@blueprintjs/core";
import { DateTime } from "luxon";

import { Link } from "../router";
import { errorMessage } from "../api/http";
import { is_typing } from "../components/HelpSheet";
import { path_segment, stringify_query } from "../selection";
import { inputQuery, input_name, input_file_url, thumbnail_url, is_browser_image, file_kind, full_path, collection_path, pretty_name, in_repository, input_git_labels } from "./api";
import { recorded_of } from "./dates";
import { CopyPathButtons } from "./CopyPaths";
import { thumbnail_retry, attempt_url, retry_delay_ms, no_preview_words, not_read_here } from "./InputGrid";
import { ref } from '../publicIds';
import FolderFiles from "./FolderFiles";
import { NonIdealState } from "../components/states";
import { useAnnotationEditor } from "./useAnnotationEditor";
import { AnnotationsPanel } from "./AnnotationsPanel";
import { MissedTag } from "../components/MissedTags";
import { useSharedPaths } from "../hooks";
import { toRelative, formatDateTime } from '../utils/dates';

const InputImage = lazy(() => import("./InputImage"));
// the viewers of runs' files, standalone (webapp/CLAUDE.md): loaded when an input of their kind shows
const AudioViewer = lazy(() => import("../viewers/audio-viewer").then(module => ({ default: module.AudioUrlViewer })));
const TextViewer = lazy(() => import("../viewers/text"));


const Shell = styled.div`
  position: fixed;
  inset: 0;
  display: flex;
  flex-direction: column;
  background: ${Colors.BLACK};
  color: ${Colors.LIGHT_GRAY5};
  outline: none;

  .qa-viewer-header {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 8px 16px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    flex-wrap: wrap;
    min-width: 0;
  }
  /* a path wraps between its folders, a folder too long for a line anywhere */
  .qa-path-part {
    display: inline-block;
    max-width: 100%;
    overflow-wrap: anywhere;
  }
  .qa-viewer-title {
    font-family: var(--qa-font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
    font-weight: 600;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .qa-viewer-body {
    flex: 1;
    display: flex;
    min-height: 0;
  }
  .qa-viewer-main {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
  }
  .qa-viewer-stage {
    flex: 1;
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 12px;
    min-height: 0;
  }
  .qa-viewer-image {
    flex: 1;
    min-width: 0;
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .qa-viewer-image > * {
    width: 100%;
  }
  /* the input, or an image that comes with it */
  .qa-viewer-pictures {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
    min-height: 0;
  }
  .qa-viewer-file {
    width: 100%;
    max-width: 1200px;
    max-height: 100%;
    overflow: auto;
  }
  .qa-viewer-text {
    background: ${Colors.DARK_GRAY2};
    border-radius: 4px;
  }
  .qa-viewer-video {
    max-width: 100%;
    max-height: 100%;
    background: ${Colors.BLACK};
  }
  .qa-viewer-switcher {
    max-width: 100%;
    overflow-x: auto;
  }
  .qa-viewer-arrow.${Classes.BUTTON} {
    flex: none;
    width: 44px;
    height: 44px;
    border-radius: 22px;
  }
  .qa-viewer-keys {
    display: flex;
    gap: 18px;
    justify-content: center;
    padding: 4px 16px 10px;
    font-size: 12px;
    flex-wrap: wrap;
  }
  .qa-viewer-aside {
    flex: 0 0 340px;
    max-width: 40vw;
    overflow-y: auto;
    background: ${Colors.DARK_GRAY1};
    border-left: 1px solid rgba(255, 255, 255, 0.06);
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 16px;
    box-sizing: border-box;
  }
  .qa-viewer-aside h2 {
    margin: 0 0 6px;
    font-size: 12px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: ${Colors.GRAY4};
  }
  dl {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    gap: 4px 12px;
    margin: 0;
    font-size: 13px;
  }
  dt {
    color: ${Colors.GRAY4};
  }
  dd {
    margin: 0;
    overflow-wrap: anywhere;
  }
  .qa-viewer-runs {
    list-style: none;
    margin: 0;
    padding: 0;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .qa-viewer-runs a {
    display: flex;
    flex-direction: column;
    padding: 6px 8px;
    border-radius: 3px;
    color: inherit;
    text-decoration: none;
  }
  .qa-viewer-runs a:hover, .qa-viewer-runs a:focus-visible {
    background: rgba(255, 255, 255, 0.06);
  }
  .qa-viewer-run-line {
    display: flex;
    gap: 6px;
    align-items: center;
    min-width: 0;
    font-size: 13px;
  }
  .qa-viewer-run-line code {
    color: ${Colors.BLUE5};
  }
  .qa-viewer-run-meta {
    font-size: 12px;
    color: ${Colors.GRAY4};
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  @media (max-width: 900px) {
    .qa-viewer-body {
      flex-direction: column;
      overflow-y: auto;
    }
    .qa-viewer-aside {
      flex: none;
      max-width: none;
      border-left: 0;
    }
  }
`;

// Whether an image loads: 'loading', 'ok' or 'error'
const useImageStatus = url => {
  const [status, setStatus] = useState({ url: null, status: 'loading' });
  useEffect(() => {
    if (!url) return;
    let alive = true;
    const image = new Image();
    const loaded = () => alive && setStatus({ url, status: 'ok' });
    const failed = () => alive && setStatus({ url, status: 'error' });
    image.addEventListener('load', loaded);
    image.addEventListener('error', failed);
    image.src = url;
    return () => {
      alive = false;
      image.removeEventListener('load', loaded);
      image.removeEventListener('error', failed);
    };
  }, [url]);
  return !url ? 'error' : status.url === url ? status.status : 'loading';
};

// Why there is no preview, in the server's words when it says (a folder it doesn't read, a file it doesn't find...).
// When it was only busy making other thumbnails (503), tries again a few times, a bit later each time, like the grid.
const NoPreview = ({ input, url, attempt, onRetry }) => {
  const shared_paths = useSharedPaths();
  const [problem, setProblem] = useState(null);
  useEffect(() => {
    let alive = true;
    let timer;
    thumbnail_retry(url, attempt).then(answer => {
      if (!alive) return;
      if (answer.retry) timer = setTimeout(onRetry, retry_delay_ms(attempt));
      else setProblem(answer);
    });
    return () => { alive = false; clearTimeout(timer); };
  }, [url, attempt, onRetry]);
  if (!problem) return <Spinner size={32} aria-label="Loading the image"/>;
  const about_format = problem.reason === 'no_thumbnail';
  const [title, why] = no_preview_words(problem, { shared_paths });
  return <NonIdealState
    className={Classes.DARK}
    icon={about_format || problem.reason === 'busy' || not_read_here(problem, { shared_paths }) ? 'media' : 'lock'}
    title={about_format ? 'No preview' : title}
    description={about_format
      ? <>The server has no decoder for this file{input.path?.includes('.') ? ` (.${input.path.split('.').pop()})` : ''}. Admins can add one for this format.</>
      : why}
  />;
};

// The file when browsers decode its format and it loads, else the server's preview
// The images that come with it (a raw's .bmp or .png, by the site's sidecar rules): the viewer switches to them
export const image_sidecars = sidecars => (sidecars ?? []).filter(file => is_browser_image(file.name));
const the_input = '';

// Text files bigger than this open as a link: the text viewer loads all of it
const max_text_bytes = 5 * 1024 ** 2;

// A file the server serves (its file browser's URL), in the viewer of its kind: audio, video, text, image
const FileView = ({ name, url, size, syncKey }) => {
  const kind = file_kind(name);
  const link = <a href={url} target="_blank" rel="noopener noreferrer">Open the file</a>;
  if (kind === 'image') return <Suspense fallback={<Spinner size={32}/>}>
    <InputImage key={syncKey ?? url} syncKey={syncKey} image={{ url, label: name, href: url }}/>
  </Suspense>;
  if (kind === 'audio') return <div className="qa-viewer-file">
    <Suspense fallback={<Spinner size={32}/>}>
      <AudioViewer key={url} src={url} name={name} height={160}/>
    </Suspense>
  </div>;
  // oxlint-disable-next-line jsx-a11y/media-has-caption -- inputs come without captions
  if (kind === 'video') return <video key={url} className="qa-viewer-video" src={url} controls preload="metadata" aria-label={name}/>;
  if (kind === 'text' && !(size > max_text_bytes)) return <div className="qa-viewer-file qa-viewer-text">
    <Suspense fallback={<Spinner size={32}/>}>
      <TextViewer key={url} text_url_new={url} filename={name} alone max_lines={60} word_wrap/>
    </Suspense>
  </div>;
  return <NonIdealState
    className={Classes.DARK}
    icon="document"
    title={kind === 'text' ? 'Too big to show' : 'No viewer for this file'}
    description={<>{kind === 'text' ? `${format_bytes(size)}: the viewer shows text files up to ${format_bytes(max_text_bytes)}.` : `QA-Board opens images, audio, videos and text here.`} {link}</>}
  />;
};

// editing: the image viewer's props for the annotations (useAnnotationEditor), on the input itself only: a sidecar's
// pixels aren't the input's
const InputPicture = ({ project, input, editing, onPreview }) => {
  const { data } = useQuery(inputQuery(project, ref(input)));
  if (data?.is_folder) return <FolderFiles project={project} input={input} data={data} FileView={FileView}/>;
  const kind = file_kind(input.path);
  if (kind && kind !== 'image') {
    if (data?.file_url) return <FileView name={input_name(input)} url={data.file_url} size={data.size}/>;
    // no file to open (in the repository, a folder the server doesn't read): the preview runs sent, if any
  }
  return <InputImageOrSidecars project={project} input={input} data={data} editing={editing} onPreview={onPreview}/>;
};

// QA-Board can't read the input's file at all (GET /inputs/<id> `not_read`: on the machines that run only, in a bucket
// that isn't connected, in the repository): said on the picture, which is at most a preview a run sent
const NotReadNotice = ({ not_read }) => <Tag minimal intent={Intent.WARNING} icon="offline" title={not_read.message}>
  {not_read.reason === 'bucket_not_connected' ? 'bucket not connected' : not_read.reason === 'bucket_refused' ? 'bucket not reached' : 'not the file'}: a preview sent by a run
</Tag>;

const InputImageOrSidecars = ({ project, input, data, editing, onPreview }) => {
  const images = image_sidecars(data?.sidecars);
  const [shown, setShown] = useState(the_input);
  const sidecar = images.find(file => file.name === shown);
  const picture = sidecar
    ? <Suspense fallback={<Spinner size={32}/>}>
      <InputImage key={sidecar.url} syncKey={`input-${input.id}`} image={{ url: sidecar.url, label: sidecar.name, href: sidecar.url }}/>
    </Suspense>
    : <InputFile project={project} input={input} not_read={data?.not_read} editing={editing} onPreview={onPreview}/>;
  if (images.length === 0) return picture;
  return <div className="qa-viewer-pictures">
    <SegmentedControl
      size="small"
      aria-label="Image shown"
      className="qa-viewer-switcher"
      value={sidecar ? sidecar.name : the_input}
      onValueChange={setShown}
      options={[{ label: input_name(input), value: the_input }, ...images.map(file => ({ label: file.name, value: file.name }))]}
    />
    {picture}
  </div>;
};

// onPreview(preview): whether the image shown is the server's preview rather than the file (annotations are in the
// file's pixels: a preview is converted)
const InputFile = ({ project, input, not_read, editing, onPreview }) => {
  const browser_image = is_browser_image(input.path);
  const file = browser_image ? input_file_url(project, input) : null;
  const file_status = useImageStatus(file);
  const use_preview = !browser_image || file_status === 'error';
  useEffect(() => {
    onPreview?.(use_preview);
    // oxlint-disable-next-line react/exhaustive-deps -- when it changes
  }, [use_preview]);
  const [attempt, setAttempt] = useState(0);
  const onRetry = useCallback(() => setAttempt(a => a + 1), []);
  // the largest the server makes
  const preview = use_preview ? attempt_url(thumbnail_url(project, input, 1024), attempt) : null;
  const preview_status = useImageStatus(preview);
  const status = use_preview ? preview_status : file_status;
  if (status === 'loading') return <Spinner size={32} aria-label="Loading the image"/>;
  if (status === 'error') return not_read
    ? <NonIdealState className={Classes.DARK} icon="offline" title="QA-Board can’t read this input" description={not_read.message}/>
    : <NoPreview input={input} url={preview} attempt={attempt} onRetry={onRetry}/>;
  const url = use_preview ? preview : file;
  return <Suspense fallback={<Spinner size={32}/>}>
    <InputImage
      key={url}
      syncKey={`input-${input.id}`}
      image={{ url, label: input_name(input), href: use_preview ? input_file_url(project, input) : url }}
      notice={use_preview && not_read ? <NotReadNotice not_read={not_read}/>
        : use_preview ? <Tag minimal icon="info-sign" title={`Browsers can't decode this format: the server decoded it into a JPEG (1024 pixels at most).${input_size_text(input)}`}>preview</Tag> : undefined}
      editing={editing}
    />
  </Suspense>;
};

const input_size_text = input => input?.image_width && input?.image_height
  ? ` Annotations are in the input's own pixels, ${input.image_width}×${input.image_height}.`
  : '';

const full_date = date => date ? formatDateTime(DateTime.fromISO(date), DateTime.DATETIME_MED) : '';
const relative = date => date ? toRelative(DateTime.fromISO(date)) : '';

// The commit page, on the run's batch, filtered on the input
export const run_location = (project, run, input) => `/${path_segment(project)}/commit/${path_segment(run.commit)}?${stringify_query({
  batch: run.batch && run.batch !== 'default' ? run.batch : undefined,
  filter: input?.path || undefined,
})}`;

// data.metadata: what runs and `qa inputs add` said about it (the Inputs page filters by it)
const metadata_of = input => {
  const metadata = input?.data?.metadata;
  return metadata && typeof metadata === 'object' && !Array.isArray(metadata) ? metadata : {};
};

// How many runs used it. Inputs of a list have the count in `runs`; an input asked for alone (GET /inputs/<id>) has the
// list of its latest runs there, and the count in `runs_count`
export const runs_count = input => typeof input?.runs_count === 'number' ? input.runs_count : typeof input?.runs === 'number' ? input.runs : null;

const plural = (n, word) => `${n.toLocaleString('en')} ${word}${n === 1 ? '' : 's'}`;

// Which batches ran on it (their names are those of the batch files), the latest first: more telling than a list of runs
const Batches = ({ project, input, onNavigate }) => {
  const { data } = useQuery(inputQuery(project, ref(input)));
  const batches = data?.batches ?? [];
  if (batches.length === 0) return null;
  return <section>
    <h2>Batches that ran it</h2>
    <ul className="qa-viewer-runs" aria-label="Batches that ran it">
      {batches.map(batch => <li key={`${batch.project}:${batch.batch}`}>
        <Link to={run_location(batch.project || project, batch, data)} onClick={onNavigate} title="Its latest run on this input">
          <span className="qa-viewer-run-line">
            <Icon icon="layers" size={12}/>
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{batch.batch || 'default'}</span>
          </span>
          <span className="qa-viewer-run-meta" title={full_date(batch.last_run_at)}>
            {[batch.project !== project ? batch.project : null, plural(batch.runs, 'run'), `last ${relative(batch.last_run_at)}`, batch.branch].filter(Boolean).join(' · ')}
          </span>
        </Link>
      </li>)}
    </ul>
  </section>;
};

// The collections that have it
const InCollections = ({ project, input, onNavigate }) => {
  const { data } = useQuery(inputQuery(project, ref(input)));
  const collections = data?.collections ?? [];
  if (collections.length === 0) return null;
  return <section>
    <h2>In collections</h2>
    <ul className="qa-viewer-runs" aria-label="Collections that have it">
      {collections.map(collection => <li key={collection.id}>
        <Link to={collection_path(project, collection)} onClick={onNavigate}>
          <span className="qa-viewer-run-line">
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{pretty_name(collection.name)}</span>
            {!collection.in_latest && <Tag minimal title={`Its latest version (${collection.latest_version}) no longer has it`}>older versions</Tag>}
          </span>
          {collection.project !== project && <span className="qa-viewer-run-meta">{collection.project}</span>}
        </Link>
      </li>)}
    </ul>
  </section>;
};

// An input of the lineage (made from, used to make): opens it in the Inputs page, on its own
const input_link = (project, input) => `/${path_segment(project)}/inputs?${stringify_query({ input: ref(input) })}`;

// What it was made from: the run's input and the run, with the file and the region (exported files saved as a
// collection, docs/design/export-to-collection.md). Runs of projects the user doesn't read are only counted.
const MadeFrom = ({ project, input, onNavigate }) => {
  const { data } = useQuery(inputQuery(project, ref(input)));
  const edges = data?.made_from ?? [];
  if (edges.length === 0) return null;
  const hidden = edges.filter(e => e.hidden).length;
  return <section>
    <h2>Made from</h2>
    <ul className="qa-viewer-runs" aria-label="Made from">
      {edges.filter(e => !e.hidden).map((edge, index) => {
        const producer = edge.producer ?? {};
        const run = edge.run;
        return <li key={index}>
          {edge.input
            ? <Link to={input_link(project, edge.input)} title={edge.input.full_path}>
                <span className="qa-viewer-run-line"><Icon icon="media" size={12}/><span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{edge.input.name}</span></span>
                <span className="qa-viewer-run-meta">the input of the run</span>
              </Link>
            : null}
          {run && !run.deleted
            ? <Link to={run_location(run.project || project, run, edge.input)} onClick={onNavigate} title="The run that made it, on its commit page">
                <span className="qa-viewer-run-line">
                  <code>{String(run.commit ?? '').slice(0, 8)}</code>
                  <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{run.batch || 'default'}</span>
                </span>
                <span className="qa-viewer-run-meta">{[run.project !== project ? run.project : null, producer.file && `its ${producer.file}`, producer.region?.name && `region ${producer.region.name}`, relative(edge.created_at)].filter(Boolean).join(' · ')}</span>
              </Link>
            : <span className="qa-viewer-run-meta" style={{ display: 'block', padding: '4px 8px' }}>
                {run?.deleted ? 'A run since deleted' : 'A run no longer there'}{producer.commit ? `, commit ${String(producer.commit).slice(0, 8)}` : ''}{producer.batch ? `, batch ${producer.batch}` : ''}{producer.file ? `: its ${producer.file}` : ''}
              </span>}
        </li>;
      })}
      {hidden > 0 && <li className={Classes.TEXT_MUTED} style={{ padding: '4px 8px', fontSize: 12 }}>{plural(hidden, 'run')} of projects you don't see</li>}
    </ul>
  </section>;
};

// The inputs made from it (exported files of its runs), the latest first
const UsedToMake = ({ project, input, onNavigate }) => {
  const { data } = useQuery(inputQuery(project, ref(input)));
  const used = data?.used_to_make;
  if (!used?.count) return null;
  return <section>
    <h2>Used to make</h2>
    <ul className="qa-viewer-runs" aria-label="Used to make">
      {used.inputs.map(made => <li key={made.id}>
        <Link to={input_link(project, made)} title={made.full_path}>
          <span className="qa-viewer-run-line"><Icon icon="media" size={12}/><span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{made.name}</span></span>
        </Link>
      </li>)}
    </ul>
    {used.count > used.inputs.length && <p className={Classes.TEXT_MUTED} style={{ margin: '4px 0 0', fontSize: 12 }}>
      The {used.inputs.length} latest of {plural(used.count, 'input')}. <Link to={`/${path_segment(project)}/inputs?origin=runs`} onClick={onNavigate}>All inputs made from runs</Link>
    </p>}
  </section>;
};

// The latest runs on it: the server lists `runs_limit` at most, and the list says when there are more
const Runs = ({ project, input, onNavigate }) => {
  const { data, isPending, error } = useQuery(inputQuery(project, ref(input)));
  if (isPending) return <p className={Classes.SKELETON}>Loading the runs that used it</p>;
  if (error) return <p style={{ color: Colors.RED5 }}>Could not load its runs: {errorMessage(error)}</p>;
  const runs = data?.runs ?? [];
  if (runs.length === 0) return <p className={Classes.TEXT_MUTED}>{runs_count(input) === 0 ? 'Not run yet: it was added before any run (qa inputs add).' : 'No runs of this project used it, or they were deleted.'}</p>;
  const total = Math.max(data?.runs_count ?? runs_count(input) ?? 0, runs.length);
  return <>
  {total > runs.length && <p className={Classes.TEXT_MUTED} style={{ margin: '0 0 4px', fontSize: 12 }}>The {runs.length} latest of {total.toLocaleString('en')} runs.</p>}
  <ul className="qa-viewer-runs" aria-label="Recent runs on it">
    {runs.map(run => <li key={run.id}>
      <Link to={run_location(run.project || project, run, data)} onClick={onNavigate}>
        <span className="qa-viewer-run-line">
          <code>{String(run.commit ?? '').slice(0, 8)}</code>
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{run.batch || 'default'}</span>
          {run.is_failed && <Tag minimal intent="danger">failed</Tag>}
          <MissedTag output={run}/>
          {run.deleted && <Tag minimal>deleted</Tag>}
          {!!input_git_labels[run.input_git] && <Tag minimal intent="warning" title={`${input_git_labels[run.input_git][1]} This run can't be reproduced from its commit.`}>{input_git_labels[run.input_git][0]}</Tag>}
        </span>
        <span className="qa-viewer-run-meta" title={full_date(run.created_date)}>
          {[run.project !== project ? run.project : null, run.branch, run.user, run.origin, relative(run.created_date)].filter(Boolean).join(' · ')}
        </span>
      </Link>
    </li>)}
  </ul>
  </>;
};

// The files that come with the input, next to it (`0001.raw` has `0001.imgprops`): the server finds them when asked
const Sidecars = ({ project, input }) => {
  const { data } = useQuery(inputQuery(project, ref(input)));
  const sidecars = data?.sidecars;
  if (!sidecars?.length) return null;
  return <section>
    <h2>Files with it</h2>
    <ul className="qa-viewer-runs" aria-label="Files with it">
      {sidecars.map(file => <li key={file.name}>
        <a href={file.url} target="_blank" rel="noopener noreferrer">
          <span className="qa-viewer-run-line"><code>{file.name}</code></span>
          <span className="qa-viewer-run-meta">{format_bytes(file.size)}</span>
        </a>
      </li>)}
    </ul>
  </section>;
};

// The input's file (a folder input's: the file browser on it), else the endpoint that serves images
const FileButton = ({ project, input }) => {
  const { data } = useQuery(inputQuery(project, ref(input)));
  const url = data?.file_url ? (data.is_folder ? `${data.file_url}/` : data.file_url) : input_file_url(project, input);
  return <AnchorButton icon={data?.is_folder ? 'folder-open' : 'download'} text={data?.is_folder ? 'Folder' : 'File'} variant="minimal" href={url} target="_blank" rel="noopener noreferrer" title={data?.is_folder ? "Open the input's folder" : "Open the input's file"}/>;
};

const format_bytes = bytes => bytes < 1024 ? `${bytes} B` : bytes < 1024 ** 2 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1024 ** 2).toFixed(1)} MB`;

const Key = ({ children }) => <kbd className={Classes.KEY}>{children}</kbd>;

// `count`, `item_at(index)`, `loadMore`: the inputs users browse (see usePagedInputs). `index`: the one shown.
// `selected` / `onToggleSelected`: to (un)select it from here.
export const InputViewer = ({ project, count, item_at, loadMore, index, onIndexChange, onClose, selected, onToggleSelected, context, onFindSimilar }) => {
  const input = item_at(index);
  const { data } = useQuery({ ...inputQuery(project, input ? ref(input) : null), enabled: !!input });
  const is_empty = data?.is_folder && data.files?.length === 0;
  // rectangles are drawn on images: not on a folder's files, sounds, videos or text
  const is_image = !data?.is_folder && (file_kind(input?.path) ?? 'image') === 'image';
  // the input's annotations: drawn and edited in the image viewer, listed in the panel
  const annotations = useAnnotationEditor({ project, input });
  // where people don't open the server's folders, it doesn't read their inputs: no file to open
  const shared_paths = useSharedPaths();
  const has_previous = index > 0;
  const has_next = index < count - 1;
  const previous = () => has_previous && onIndexChange(index - 1);
  const next = () => {
    if (!has_next) return;
    if (!item_at(index + 1)) loadMore?.();
    onIndexChange(index + 1);
  };
  useEffect(() => {
    // the next inputs before users get there
    if (has_next && !item_at(Math.min(count - 1, index + 5))) loadMore?.();
  });
  useEffect(() => {
    const onKeyDown = event => {
      if (event.defaultPrevented || is_typing(event.target) || event.target.closest?.('input[type="range"], [role="slider"], [role="menu"], [role="listbox"]')) return;
      // the arrows move the selected annotation (the image viewer) when it can be edited: a read-only one doesn't move,
      // and the arrows still go to the previous and next inputs
      if (annotations.selected_editable) return;
      if (event.key === 'ArrowLeft' && !event.altKey && !event.metaKey && !event.ctrlKey) {
        event.preventDefault();
        previous();
      } else if (event.key === 'ArrowRight' && !event.altKey && !event.metaKey && !event.ctrlKey) {
        event.preventDefault();
        next();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  const name = input ? input_name(input) : '';
  const shell = useRef(null);
  return <Overlay2
    childRef={shell}
    isOpen
    onClose={onClose}
    // Esc stops drawing, unselects the annotation, or closes the group's dialog first
    canEscapeKeyClose={!annotations.captures_escape}
    hasBackdrop={false}
    autoFocus
    enforceFocus
    usePortal
    className={Classes.DARK}
    transitionDuration={0}
  >
    <Shell ref={shell} role="dialog" aria-modal="true" aria-label={input ? `${name}, ${index + 1} of ${count}` : 'Input'} className={Classes.DARK} tabIndex={-1}>
      <header className="qa-viewer-header">
        <Button icon="cross" text={<>Close <Key>Esc</Key></>} onClick={onClose} aria-label="Close the viewer"/>
        <span className="qa-viewer-title" title={input ? full_path(input) : undefined}>{name || <span className={Classes.SKELETON}>loading</span>}</span>
        <span className={Classes.TEXT_MUTED} style={{ fontSize: 13, whiteSpace: 'nowrap' }}>
          {context ? `${context} · ` : ''}{(index + 1).toLocaleString('en')} of {count.toLocaleString('en')}
        </span>
        <span style={{ flex: 1 }}/>
        {!!onToggleSelected && input && <Checkbox style={{ margin: 0 }} checked={!!selected} onChange={() => onToggleSelected(index)} label="Selected"/>}
        {input && onFindSimilar && <Button icon="predictive-analysis" text="Find similar" variant="minimal" onClick={() => onFindSimilar(input)} title="The inputs that look like this one, the most similar first (smart search)"/>}
        {input && <CopyPathButtons paths={[full_path(input)]} variant="minimal"/>}
        {input && shared_paths && !in_repository(input) && <FileButton project={project} input={input}/>}
      </header>
      <div className="qa-viewer-body">
        <div className="qa-viewer-main">
          <div className="qa-viewer-stage">
            <Button className="qa-viewer-arrow" icon="chevron-left" size="large" aria-label="Previous input" disabled={!has_previous} onClick={previous}/>
            <div className="qa-viewer-image">
              {input ? <InputPicture key={input.id} project={project} input={input} editing={annotations.viewer} onPreview={annotations.setPreview}/> : <Spinner size={32} aria-label="Loading the input"/>}
            </div>
            <Button className="qa-viewer-arrow" icon="chevron-right" size="large" aria-label="Next input" disabled={!has_next} onClick={next}/>
          </div>
          <div className={`qa-viewer-keys ${Classes.TEXT_MUTED}`}>
            <span><Key>←</Key> <Key>→</Key> {annotations.selected_editable ? 'move the annotation (Shift: 10 px)' : 'previous / next'}</span>
            {annotations.can_draw && <span><Key>R</Key> draw{annotations.selected_editable ? <>, <Key>Del</Key> delete</> : null}</span>}
            {input && !is_empty && (file_kind(input.path) ?? 'image') === 'image' && <span><Key>f</Key> full screen, <Key>+</Key> <Key>−</Key> zoom, <Key>a</Key> histogram</span>}
            {data?.is_folder && data.files?.length > 1 && <span><Key>,</Key> <Key>.</Key> previous / next frame</span>}
            <span><Key>Esc</Key> {annotations.drawing ? 'stop drawing' : annotations.selected !== null ? 'unselect' : 'back to the grid'}</span>
          </div>
        </div>
        {input && <aside className="qa-viewer-aside" aria-label="About this input">
          {is_image && <AnnotationsPanel editor={annotations}/>}
          <section>
            <h2>Details</h2>
            <dl>
              <dt>Path</dt><dd>
                <code>{full_path(input).split(/(?<=[/\\])/).map((part, i) => <span key={i} className="qa-path-part">{part}</span>)}</code>
                {/* the why in a tooltip: the details stay a list */}
                {in_repository(input) && <p style={{ margin: '4px 0 0' }}>
                  <Tag minimal icon="git-repo" title="Relative to the folder of the project's qaboard.yaml, as it was at each run's commit. QA-Board doesn't keep these files: runs whose input wasn't committed can't be reproduced.">in the repository</Tag>
                </p>}
              </dd>
              {/* what the clock said where it was recorded: no time zone, so no "2 hours ago" */}
              {recorded_of(input)?.from === 'recorded' && <><dt>Recorded</dt><dd title="From its metadata, or what the camera wrote in the image (EXIF)">{full_date(input.recorded_at)}</dd></>}
              {recorded_of(input)?.from === 'file' && <><dt>Recorded</dt><dd title="It doesn't say when it was recorded: this is when its file was created">{full_date(input.file_created_at)} <span className={Classes.TEXT_MUTED}>(its file)</span></dd></>}
              {!!input.file_modified_at && <><dt>Modified</dt><dd title="When its file was last modified">{full_date(input.file_modified_at)}</dd></>}
              {!!input.file_owner && <><dt>Owner</dt><dd title="The account that owns its file on the server">{input.file_owner}</dd></>}
              {runs_count(input) !== null && <><dt>Runs</dt><dd>{runs_count(input).toLocaleString('en')}</dd></>}
              {/* added before any run (`qa inputs add`): its dates are when it was added */}
              {runs_count(input) === 0
                ? !!input.first_run_at && <><dt>Added</dt><dd title={full_date(input.first_run_at)}>{relative(input.first_run_at)}</dd></>
                : <>
                  {!!input.first_run_at && <><dt>First used</dt><dd title={full_date(input.first_run_at)}>{relative(input.first_run_at)}</dd></>}
                  {!!input.last_run_at && <><dt>Last used</dt><dd title={full_date(input.last_run_at)}>{relative(input.last_run_at)}</dd></>}
                </>}
            </dl>
          </section>
          {Object.keys(metadata_of(input)).length > 0 && <section>
            <h2>Metadata</h2>
            <dl>
              {Object.entries(metadata_of(input)).map(([key, value]) => <Fragment key={key}>
                <dt title={key}>{key}</dt><dd>{typeof value === 'string' ? value : JSON.stringify(value)}</dd>
              </Fragment>)}
            </dl>
          </section>}
          <MadeFrom project={project} input={input} onNavigate={onClose}/>
          <UsedToMake project={project} input={input} onNavigate={onClose}/>
          <Sidecars project={project} input={input}/>
          <InCollections project={project} input={input} onNavigate={onClose}/>
          <Batches project={project} input={input} onNavigate={onClose}/>
          <section>
            <h2>Recent runs</h2>
            <Runs project={project} input={input} onNavigate={onClose}/>
          </section>
        </aside>}
      </div>
    </Shell>
  </Overlay2>;
};
