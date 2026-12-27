// An input full screen: the image viewer on its file (or the server's preview when browsers can't decode it),
// previous / next with the arrows, and the runs of the project that used it.
import { Fragment, Suspense, lazy, useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import styled from "styled-components";
import { AnchorButton, Button, Checkbox, Classes, Colors, Icon, Overlay2, SegmentedControl, Spinner, Tag } from "@blueprintjs/core";
import { DateTime } from "luxon";

import { Link } from "../router";
import { errorMessage } from "../api/http";
import { is_typing } from "../components/HelpSheet";
import { path_segment, stringify_query } from "../selection";
import { inputQuery, input_name, input_file_url, thumbnail_url, is_browser_image, full_path, collection_path, pretty_name, in_repository, input_git_labels } from "./api";
import { CopyPathButtons } from "./CopyPaths";
import { thumbnail_retry, no_preview_words, not_read_here } from "./InputGrid";
import { ref } from '../publicIds';
import { NonIdealState } from "../components/states";
import { useAnnotationEditor } from "./useAnnotationEditor";
import { AnnotationsPanel } from "./AnnotationsPanel";
import { useSharedPaths } from "../hooks";

const InputImage = lazy(() => import("./InputImage"));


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

// Why there is no preview, in the server's words when it says (a folder it doesn't read, a file it doesn't find...)
const NoPreview = ({ input, url }) => {
  const shared_paths = useSharedPaths();
  const [problem, setProblem] = useState(null);
  useEffect(() => {
    let alive = true;
    if (url) thumbnail_retry(url, 0).then(answer => alive && !answer.retry && setProblem(answer));
    return () => { alive = false; };
  }, [url]);
  const about_format = !problem || problem.reason === 'no_thumbnail';
  const [title, why] = no_preview_words(problem, { shared_paths });
  return <NonIdealState
    className={Classes.DARK}
    icon={about_format || not_read_here(problem, { shared_paths }) ? 'media' : 'lock'}
    title={about_format ? 'No preview' : title}
    description={about_format
      ? <>The server has no decoder for this file{input.path?.includes('.') ? ` (.${input.path.split('.').pop()})` : ''}. Sites add decoders for their formats: see <em>Thumbnails</em> in the admin docs.</>
      : why}
  />;
};

// The file when browsers decode its format and it loads, else the server's preview
// The images that come with it (a raw's .bmp or .png, by the site's sidecar rules): the viewer switches to them
export const image_sidecars = sidecars => (sidecars ?? []).filter(file => is_browser_image(file.name));
const the_input = '';

// editing: the image viewer's props for the annotations (useAnnotationEditor), on the input itself only: a sidecar's
// pixels aren't the input's
const InputPicture = ({ project, input, editing, onPreview }) => {
  const { data } = useQuery(inputQuery(project, ref(input)));
  const images = image_sidecars(data?.sidecars);
  const [shown, setShown] = useState(the_input);
  const sidecar = images.find(file => file.name === shown);
  const picture = sidecar
    ? <Suspense fallback={<Spinner size={32}/>}>
      <InputImage key={sidecar.url} syncKey={`input-${input.id}`} image={{ url: sidecar.url, label: sidecar.name, href: sidecar.url }}/>
    </Suspense>
    : <InputFile project={project} input={input} editing={editing} onPreview={onPreview}/>;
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
const InputFile = ({ project, input, editing, onPreview }) => {
  const browser_image = is_browser_image(input.path);
  const file = browser_image ? input_file_url(project, input) : null;
  const file_status = useImageStatus(file);
  const use_preview = !browser_image || file_status === 'error';
  useEffect(() => {
    onPreview?.(use_preview);
    // oxlint-disable-next-line react/exhaustive-deps -- when it changes
  }, [use_preview]);
  // the largest the server makes
  const preview = use_preview ? thumbnail_url(project, input, 1024) : null;
  const preview_status = useImageStatus(preview);
  const status = use_preview ? preview_status : file_status;
  if (status === 'loading') return <Spinner size={32} aria-label="Loading the image"/>;
  if (status === 'error') return <NoPreview input={input} url={preview}/>;
  const url = use_preview ? preview : file;
  return <Suspense fallback={<Spinner size={32}/>}>
    <InputImage
      key={url}
      syncKey={`input-${input.id}`}
      image={{ url, label: input_name(input), href: use_preview ? input_file_url(project, input) : url }}
      notice={use_preview ? <Tag minimal icon="info-sign" title={`Browsers can't decode this format: the server decoded it into a JPEG (1024 pixels at most).${input_size_text(input)}`}>preview</Tag> : undefined}
      editing={editing}
    />
  </Suspense>;
};

const input_size_text = input => input?.image_width && input?.image_height
  ? ` Annotations are in the input's own pixels, ${input.image_width}×${input.image_height}.`
  : '';

const full_date = date => date ? DateTime.fromISO(date).toLocaleString(DateTime.DATETIME_MED) : '';
const relative = date => date ? DateTime.fromISO(date).toRelative() : '';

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

const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`;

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
  {total > runs.length && <p className={Classes.TEXT_MUTED} style={{ margin: '0 0 4px', fontSize: 12 }}>The {runs.length} latest of {total.toLocaleString()} runs.</p>}
  <ul className="qa-viewer-runs" aria-label="Recent runs on it">
    {runs.map(run => <li key={run.id}>
      <Link to={run_location(run.project || project, run, data)} onClick={onNavigate}>
        <span className="qa-viewer-run-line">
          <code>{String(run.commit ?? '').slice(0, 8)}</code>
          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{run.batch || 'default'}</span>
          {run.is_failed && <Tag minimal intent="danger">failed</Tag>}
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

const format_bytes = bytes => bytes < 1024 ? `${bytes} B` : bytes < 1024 ** 2 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1024 ** 2).toFixed(1)} MB`;

const Key = ({ children }) => <kbd className={Classes.KEY}>{children}</kbd>;

// `count`, `item_at(index)`, `loadMore`: the inputs users browse (see usePagedInputs). `index`: the one shown.
// `selected` / `onToggleSelected`: to (un)select it from here.
export const InputViewer = ({ project, count, item_at, loadMore, index, onIndexChange, onClose, selected, onToggleSelected, context }) => {
  const input = item_at(index);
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
      if (event.defaultPrevented || is_typing(event.target) || event.target.closest?.('[role="slider"], [role="menu"], [role="listbox"]')) return;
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
          {context ? `${context} · ` : ''}{(index + 1).toLocaleString()} of {count.toLocaleString()}
        </span>
        <span style={{ flex: 1 }}/>
        {!!onToggleSelected && input && <Checkbox style={{ margin: 0 }} checked={!!selected} onChange={() => onToggleSelected(index)} label="Selected"/>}
        {input && <CopyPathButtons paths={[full_path(input)]} variant="minimal"/>}
        {input && shared_paths && !in_repository(input) && <AnchorButton icon="download" text="File" variant="minimal" href={input_file_url(project, input)} target="_blank" rel="noopener noreferrer" title="Open the input's file"/>}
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
            <span><Key>f</Key> full screen, <Key>+</Key> <Key>−</Key> zoom, <Key>a</Key> histogram</span>
            <span><Key>Esc</Key> {annotations.drawing ? 'stop drawing' : annotations.selected !== null ? 'unselect' : 'back to the grid'}</span>
          </div>
        </div>
        {input && <aside className="qa-viewer-aside" aria-label="About this input">
          <AnnotationsPanel editor={annotations}/>
          <section>
            <h2>Details</h2>
            <dl>
              <dt>Path</dt><dd>
                <code>{full_path(input).split(/(?<=[/\\])/).map((part, i) => <span key={i} className="qa-path-part">{part}</span>)}</code>
                {in_repository(input) && <p className={Classes.TEXT_MUTED} style={{ margin: '4px 0 0', fontSize: 12 }}>
                  <Tag minimal icon="git-repo">in the repository</Tag> Relative to the folder of the project's <code>qaboard.yaml</code>, as it
                  was at each run's commit. QA-Board doesn't keep these files: runs whose input wasn't committed can't be reproduced.
                </p>}
              </dd>
              {runs_count(input) !== null && <><dt>Runs</dt><dd>{runs_count(input).toLocaleString()}</dd></>}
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
