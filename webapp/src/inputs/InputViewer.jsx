// An input full screen: its picture (InputPicture.jsx), its annotations, previous / next, and the runs of the project that used it.
import { Fragment, useEffect, useLayoutEffect, useRef } from "react";
import { useQuery } from "@tanstack/react-query";
import styled from "styled-components";
import { AnchorButton, Button, Checkbox, Classes, Colors, Icon, Overlay2, Spinner, Tag } from "@blueprintjs/core";

import { Link } from "../routing/router";
import { errorMessage } from "../api/http";
import { is_typing } from "../components/HelpSheet";
import { path_segment, stringify_query } from "../routing/selection";
import { inputQuery, input_name, input_file_url, file_kind, full_path, collection_path, pretty_name, in_repository, input_git_labels } from "./api";
import { recorded_of, full_date, relative } from "./dates";
import { CopyPathButtons } from "./CopyPaths";
import { input_link } from "./address";
import { InputPicture, format_bytes } from "./InputPicture";
import { ref } from '../publicIds';
import { useAnnotationEditor } from "./useAnnotationEditor";
import { AnnotationsPanel } from "./AnnotationsPanel";
import { RegionLabel } from "./RegionLabel";
import { try_now, useUnsavedStore } from "./keepTrying";
import { MissedTag } from "../components/MissedTags";
import { usePreloadedInputs } from "./preload";
import { useSharedPaths } from "../hooks/server";
import { plural_number } from "../utils/plural";
import { alt_key, ctrl_key } from "../utils/keyNames";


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
  /* the thumbnail, where the image viewer will show the image, under its toolbar (InputImage.jsx: its maxHeight) */
  .qa-viewer-opening {
    padding-top: 58px;
    text-align: center;
  }
  .qa-viewer-opening img {
    width: min(100%, (100vh - 190px) * var(--qa-aspect));
    aspect-ratio: var(--qa-aspect);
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
  /* the label of a region is over what's around */
  .qa-viewer-player {
    width: 100%;
    max-width: 1200px;
  }
  .qa-viewer-text {
    background: ${Colors.DARK_GRAY2};
    border-radius: 4px;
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
  .qa-viewer-footer {
    display: flex;
    align-items: center;
    gap: 6px 18px;
    flex-wrap: wrap;
    min-height: 24px;
    padding: 4px 16px 10px;
    font-size: 12px;
  }
  .qa-viewer-said {
    flex: 1 1 220px;
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    color: ${Colors.LIGHT_GRAY5};
  }
  .qa-viewer-said [role="status"] {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .qa-viewer-unsaved {
    color: ${Colors.ORANGE5};
  }
  .qa-viewer-saved {
    flex: none;
    color: ${Colors.GRAY4};
  }
  .qa-viewer-keys {
    display: flex;
    gap: 4px 18px;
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
  .qa-viewer-aside dl {
    display: grid;
    grid-template-columns: auto minmax(0, 1fr);
    gap: 4px 12px;
    margin: 0;
    font-size: 13px;
  }
  .qa-viewer-aside dt {
    color: ${Colors.GRAY4};
  }
  .qa-viewer-aside dd {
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
  /* the picture has the whole width, the arrows are under it */
  @media (max-width: 600px) {
    .qa-viewer-stage {
      flex-wrap: wrap;
      justify-content: space-between;
      padding: 8px;
    }
    .qa-viewer-image {
      order: -1;
      flex: 0 0 100%;
      height: auto;
    }
  }
  /* no keyboard: nothing to say about its keys */
  @media (pointer: coarse) {
    .qa-viewer-keys {
      display: none;
    }
  }
`;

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
            {[batch.project !== project ? batch.project : null, plural_number(batch.runs, 'run'), `last ${relative(batch.last_run_at)}`, batch.branch].filter(Boolean).join(' · ')}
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
      {hidden > 0 && <li className={Classes.TEXT_MUTED} style={{ padding: '4px 8px', fontSize: 12 }}>{plural_number(hidden, 'run')} of projects you don't see</li>}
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
      The {used.inputs.length} latest of {plural_number(used.count, 'input')}. <Link to={`/${path_segment(project)}/inputs?origin=runs`} onClick={onNavigate}>All inputs made from runs</Link>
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


const Key = ({ children }) => <kbd className={Classes.KEY}>{children}</kbd>;

// What was just done, with Undo, and whether it's saved. Always there: nothing moves when it says something
const Said = ({ editor }) => {
  const { said, saving } = editor;
  const { waiting, why } = useUnsavedStore();
  if (waiting > 0) return <div className="qa-viewer-said">
    <span role="status" className="qa-viewer-unsaved"><Icon icon="warning-sign" size={12}/> {plural_number(waiting, 'change')} not saved yet: {why.replace(/\.$/, '')}. Trying again…</span>
    <Button size="small" variant="minimal" icon="refresh" text="Now" title="Try to save again now" onClick={try_now}/>
  </div>;
  return <div className="qa-viewer-said">
    <span role="status">{said?.message ?? ''}</span>
    {said?.undo && <Button size="small" variant="minimal" icon="undo" text="Undo" title={`Undo (${ctrl_key}+Z)`} onClick={said.undo}/>}
    {(saving || said?.saved) && <span className="qa-viewer-saved">{saving ? 'Saving…' : <><Icon icon="tick" size={12}/> Saved</>}</span>}
  </div>;
};

// The keys that matter now: what's selected, else drawing, else browsing. The others are in the viewers' help
const Keys = ({ editor, is_image, can_annotate, has_frames }) => {
  const { media, marking, drawing, can_draw, selected, selected_editable, active_label, label_keys, labeling } = editor;
  const draws = can_annotate && can_draw;
  if (labeling && selected !== null) return <div className="qa-viewer-keys">
    <span><Key>Enter</Key> save</span>
    <span><Key>Tab</Key> complete, then why it’s there</span>
    {media !== 'image' && <span><Key>Shift</Key>+<Key>Space</Key> play it</span>}
    {label_keys.keys.length > 0 && <span><Key>1</Key>{label_keys.keys.length > 1 && <>–<Key>{label_keys.keys.length}</Key></>} labels</span>}
    <span><Key>Page Down</Key> save, next input</span>
    <span><Key>Esc</Key> skip</span>
  </div>;
  return <div className="qa-viewer-keys">
    {selected_editable ? <>
      <span><Key>Enter</Key> label</span>
      {label_keys.keys.length > 0 && <span><Key>1</Key>{label_keys.keys.length > 1 && <>–<Key>{label_keys.keys.length}</Key></>} labels</span>}
      <span><Key>←</Key> <Key>→</Key> move, with <Key>{alt_key}</Key> {media === 'audio' ? 'its end' : 'resize'}</span>
      <span><Key>Del</Key> delete</span>
      <span><Key>{ctrl_key}</Key>+<Key>D</Key> duplicate</span>
      {media === 'image' && <span><Key>z</Key> zoom on it</span>}
    </> : <>
      {media === 'image'
        ? <span><Key>←</Key> <Key>→</Key> previous / next</span>
        : <><span><Key>Space</Key> play</span><span><Key>Page Down</Key> next input</span></>}
      {draws && media !== 'audio' && <span><Key>R</Key> {drawing ? 'stop drawing' : 'draw'}</span>}
      {draws && drawing && label_keys.keys.length > 0 && <span><Key>1</Key>{label_keys.keys.length > 1 && <>–<Key>{label_keys.keys.length}</Key></>} {active_label ? 'another label' : 'choose the label first'}</span>}
      {draws && !drawing && !is_image && <span><Key>I</Key> <Key>O</Key> mark the start, the end</span>}
      {is_image && !drawing && <span><Key>f</Key> full screen, <Key>+</Key> <Key>−</Key> zoom, <Key>a</Key> histogram</span>}
      {has_frames && <span><Key>,</Key> <Key>.</Key> previous / next frame</span>}
    </>}
    <span><Key>Esc</Key> {marking ? 'forget the start' : selected !== null ? 'unselect' : drawing && draws ? 'stop drawing' : 'back to the grid'}</span>
  </div>;
};

// `count`, `item_at(index)`, `loadMore`: the inputs users browse (see usePagedInputs). `index`: the one shown.
// `selected` / `onToggleSelected`: to (un)select it from here.
export const InputViewer = ({ project, count, item_at, loadMore, index, onIndexChange, onClose, selected, onToggleSelected, context, onFindSimilar }) => {
  const input = item_at(index);
  const { data } = useQuery({ ...inputQuery(project, input ? ref(input) : null), enabled: !!input });
  const is_empty = data?.is_folder && data.files?.length === 0;
  // regions are marked on images, sounds and videos: not on text, nor on a folder's files (which one would they be on?)
  const kind = file_kind(input?.path) ?? 'image';
  const is_image = !data?.is_folder && kind === 'image';
  const can_annotate = !data?.is_folder && (kind === 'image' || (['audio', 'video'].includes(kind) && !!data?.file_url));
  // the input's annotations: drawn and edited in the viewers, listed in the panel
  const annotations = useAnnotationEditor({ project, input, media: ['audio', 'video'].includes(kind) ? kind : 'image' });
  // where people don't open the server's folders, it doesn't read their inputs: no file to open
  const shared_paths = useSharedPaths();
  const has_previous = index > 0;
  const has_next = index < count - 1;
  const shell = useRef(null);
  usePreloadedInputs({ project, around: [has_next && item_at(index + 1), has_previous && item_at(index - 1)] });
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
      if (event.defaultPrevented) return;
      // in a dialog over the viewer: its own
      const dialog = event.target.closest?.('[role="dialog"], [role="alertdialog"]');
      if (dialog && dialog !== shell.current) return;
      const plain = !event.altKey && !event.metaKey && !event.ctrlKey && !event.shiftKey;
      const go = plain && ({ PageDown: next, PageUp: previous, ...(is_image ? { j: next, k: previous } : {}) })[event.key];
      // the page keys also work from a label being typed: it's saved, like when people click elsewhere
      if (go && (!is_typing(event.target) || (event.key.startsWith('Page') && event.target.closest?.('[data-label-field]')))) {
        event.preventDefault();
        return go();
      }
      if (is_typing(event.target) || event.target.closest?.('input[type="range"], [role="slider"], [role="menu"], [role="listbox"]')) return;
      if ((event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === 'v' && can_annotate) {
        event.preventDefault();
        if (event.repeat) return;
        return annotations.copyFrom(index > 0 ? item_at(index - 1) : null);
      }
      if (plain && (event.key === 'Delete' || event.key === 'Backspace') && annotations.selected === null && annotations.removeTicked()) return event.preventDefault();
      // the arrows move the selected annotation (the viewers) when it can be edited: a read-only one doesn't move,
      // and the arrows still go to the previous and next inputs. On sounds and videos they go through time
      if (annotations.selected_editable || !plain || annotations.media !== 'image') return;
      const arrow = { ArrowLeft: previous, ArrowRight: next }[event.key];
      if (!arrow) return;
      event.preventDefault();
      arrow();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  const editing = { ...annotations.viewer, renderSelectedRegion: () => <RegionLabel editor={annotations}/> };
  const name = input ? input_name(input) : '';
  // The keys are always for the viewer: what had the focus may go away (a region deleted, a field saved), and leave it to the page
  const keep_focus = () => {
    const root = shell.current;
    if (!root || document.activeElement !== document.body) return;
    if (!document.fullscreenElement || document.fullscreenElement.contains(root)) root.focus({ preventScroll: true });
  };
  useLayoutEffect(keep_focus);
  useEffect(() => {
    // once what takes the focus has it, if anything does
    const later = () => setTimeout(keep_focus);
    document.addEventListener('focusout', later);
    document.addEventListener('fullscreenchange', later);
    return () => {
      document.removeEventListener('focusout', later);
      document.removeEventListener('fullscreenchange', later);
    };
  }, []);
  // on a small screen, people scrolled to its annotations: the next input's picture is at the top
  const body = useRef(null);
  useEffect(() => { if (body.current) body.current.scrollTop = 0; }, [index]);
  // closed: to the way back to where people come from, if the page has one, else to where they are in the grid
  const latest_index = useRef(index);
  useEffect(() => { latest_index.current = index; });
  useEffect(() => () => {
    requestAnimationFrame(() => !shell.current && (document.querySelector('[data-after-viewer]') ?? document.querySelector(`[role="gridcell"][data-index="${latest_index.current}"]`))?.focus());
  }, []);
  return <Overlay2
    childRef={shell}
    isOpen
    onClose={onClose}
    // Esc stops drawing, unselects the annotation, or closes the group's dialog first
    canEscapeKeyClose={!annotations.captures_escape}
    // it covers the page: what's outside is what opens over it, like a message
    canOutsideClickClose={false}
    hasBackdrop={false}
    autoFocus
    enforceFocus
    usePortal
    className={Classes.DARK}
    transitionDuration={0}
  >
    <Shell ref={shell} role="dialog" aria-modal="true" aria-label={input ? `${name}, ${index + 1} of ${count}` : 'Input'} className={Classes.DARK} tabIndex={-1} aria-live="off">
      <div className="qa-sr-only" role="status">{name && `${name}, ${index + 1} of ${count}`}</div>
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
      <div className="qa-viewer-body" ref={body}>
        <div className="qa-viewer-main">
          <div className="qa-viewer-stage">
            <Button className="qa-viewer-arrow" icon="chevron-left" size="large" aria-label="Previous input" disabled={!has_previous} onClick={previous}/>
            <div className="qa-viewer-image">
              {input ? <InputPicture key={input.id} project={project} input={input} editing={can_annotate ? editing : undefined} onPicture={annotations.setPicture}/> : <Spinner size={32} aria-label="Loading the input"/>}
            </div>
            <Button className="qa-viewer-arrow" icon="chevron-right" size="large" aria-label="Next input" disabled={!has_next} onClick={next}/>
          </div>
          <footer className={`qa-viewer-footer ${Classes.TEXT_MUTED}`}>
            <Said editor={annotations}/>
            <Keys editor={annotations} is_image={is_image && !!input && !is_empty} can_annotate={can_annotate} has_frames={data?.is_folder && data.files?.length > 1}/>
          </footer>
        </div>
        {input && <aside className="qa-viewer-aside" aria-label="About this input">
          {can_annotate && <AnnotationsPanel editor={annotations}/>}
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
