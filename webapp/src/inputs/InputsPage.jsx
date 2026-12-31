// /<project>/inputs: every input the project's runs (and its subprojects') used, to find some and save them as a
// collection. The URL says what's shown, so links can be shared:
//   ?q=<search>&folder=<folder of the full paths>&meta=<{key: [values]}, JSON>&database=<database>&live=0 (also inputs
//   whose runs were all deleted)&recorded=<days>&modified=<days> (2025-03-01..2025-03-31, dates.js)&missing=show|only (inputs whose file the server found missing: hidden by default)
//   &unreachable=show|only (inputs in folders the server doesn't see, "not on the server": hidden by default, but those
//   in the viewer's home folder)
//   &sort=path&input=<path> (the viewer: address.js)
//   &ask=<text> or &similar=<input id>: smart search, the inputs that match ranked by what they show (servers with an
//   embeddings service: `smart_search` in /api/v1/config, backend/embeddings.py; and on for the project: `smart_search` in
//   the inputs' answer, Admin → Settings → Smart search)
//   &annotation_set=<id>&label=<label>&has_annotations=1: by their annotations, in sets (docs/rfcs/input-annotations.md)
// Users see full paths (database/path joined): the folders start at the deepest one every input is in.
//   &add_to=<collection id>: users came from a collection to add inputs to it
// Selecting: by hand in the grid, "Select all loaded", or "Select all N matching" (the ids of every match, up to what a
// collection holds, from GET /inputs?fields=id: the dialogs work from ids, without every Input loaded).
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import styled from "styled-components";
import {
  AnchorButton, Button, Classes, Colors, HTMLSelect, Icon, InputGroup, Intent,
  PopoverNext, Switch, Tag, Tooltip,
} from "@blueprintjs/core";

import { Link, history } from "../routing/router";
import { useSelected, updateSelected } from "../routing/selection";
import { useUrlText } from "../hooks/useUrlText";
import { useSiteConfig, useSharedPaths } from "../hooks/server";
import { errorMessage } from "../api/http";
import { is_typing } from "../components/HelpSheet";
import { usePageTitle, join_title, project_name } from "../routing/pageTitle";
import {
  inputsQuery, inputQuery, inputs_filters_from_query, inputs_defaults_of, inputs_sorts, folder_from, foldersQuery, folder_children, in_folder,
  meta_sort, parse_meta_sort, sort_label, facetsQuery,
  database_label, input_name, annotation_sets_path, collection_path, pretty_name, collectionQuery, fetchMatchingIds, filters_key, full_path,
  max_collection_inputs, selection_provenance, stringify_meta, describe_meta, is_smart, looks_like_path,
} from "./api";
import { annotationGroupsQuery } from "./annotations";
import { Metadata } from "./Metadata";
import { Dates } from "./Dates";
import { date_kinds, describe_days } from "./dates";
import { default_input_meta, missing_badge } from "./InputGrid";
import { useCheckFiles, CheckFilesStatus } from "./CheckFiles";
import { usePagedInputs } from "./usePaged";
import { InputGrid } from "./InputGrid";
import { CopyPathButtons } from "./CopyPaths";
import { InputViewer } from "./InputViewer";
import { usePreloadedViewer } from "./preload";
import { input_address, no_input } from "./address";
import { usePicked } from "./picked";
import { PickedRegions } from "./PickedRegions";
import { useOpenedInput, SamePathDialog, NoSuchInput } from "./opened";
import { SaveCollectionDialog, AddToCollectionDialog } from "./CollectionDialogs";
import { CollectionsPanel } from "./CollectionsPanel";
import { collections_icon } from "./icons";
import { useCollections } from "./hooks";
import { empty_selection, toggle_selection, select_matching, selected_inputs } from "./gridSelection";
import { toaster } from "../toaster";
import { ViewError, NonIdealState } from "../components/states";
import { ref, parse_ref } from '../publicIds';
import { Callout } from "../components/headings";
import { plural_number } from "../utils/plural";


// Saving collections needs the collections.write permission: developers and owners of the project
export const who_can_write = project => `Only developers and owners of ${project} can change its shared collections: ask an owner of the project for the developer role.`;
export const who_can_create = 'Sign in to save collections.';
// "not on the server", in words
const not_on_server_why = 'In folders the QA-Board server doesn’t see, e.g. other people’s home folders: no thumbnails. Those in your own home folder are always shown.';
// A button that needs it: disabled with a tooltip that says who can. AnchorButton: disabled Buttons don't show tooltips.
export const WriteButton = ({ allowed, who, ...props }) => allowed
  ? <Button {...props}/>
  : <Tooltip content={who} placement="top"><AnchorButton {...props} onClick={undefined} disabled/></Tooltip>;


// Below the fixed navbar, like the project's other pages. Not a `main`: App.jsx has the project pages' only one
export const Page = styled.div`
  box-sizing: border-box;
  width: 100%;
  min-width: 0;
  padding: 66px clamp(16px, 3%, 32px) 96px;
  display: flex;
  flex-direction: column;
  gap: 16px;

  h1.${Classes.HEADING} {
    margin: 0;
  }
  .qa-lede {
    margin: 4px 0 0;
    max-width: 720px;
  }
`;

const Layout = styled.div`
  display: flex;
  gap: 24px;
  align-items: flex-start;
  flex-wrap: wrap;
  /* its width, not the window's: the sidebar may take half of a phone's */
  container: inputs / inline-size;

  .qa-inputs-aside {
    flex: 0 1 260px;
    min-width: 200px;
    display: flex;
    flex-direction: column;
    gap: 20px;
    position: sticky;
    top: 66px;
    max-height: calc(100vh - 82px);
    overflow-y: auto;
    padding-right: 4px;
  }
  .qa-inputs-main {
    flex: 999 1 520px;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .qa-facet-title {
    margin: 0 0 6px;
    font-size: 12px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }
  .qa-folder-title {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 4px;
  }
  .qa-folder-title .qa-facet-title {
    margin: 0;
  }
  .qa-tree-list {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  /* on the group: InputGroup's style goes to its <input>, and a margin there moves the text off the icon */
  .qa-folder-filter {
    margin: 4px 0;
  }
  /* the paths' search, above the folders it narrows (the main box is the smart search) */
  .qa-path-search {
    margin-bottom: 4px;
  }
  .qa-folder-tree {
    max-height: 45vh;
    overflow-y: auto;
  }
  .qa-tree-row {
    display: flex;
    align-items: center;
    min-width: 0;
  }
  .qa-tree-toggle, .qa-tree-name {
    border: 0;
    border-radius: 3px;
    background: transparent;
    color: inherit;
    font: inherit;
    font-size: 13px;
    cursor: pointer;
  }
  .qa-tree-toggle {
    flex: none;
    display: inline-flex;
    padding: 5px 3px;
    color: ${Colors.GRAY3};
  }
  .qa-tree-toggle:disabled {
    cursor: default;
  }
  .qa-tree-name {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 3px 6px;
    text-align: left;
  }
  .qa-tree-name .${Classes.MONOSPACE_TEXT} {
    font-size: 12px;
  }
  .qa-tree-root {
    margin-left: 2px;
  }
  .qa-tree-toggle:not(:disabled):hover, .qa-tree-toggle:focus-visible, .qa-tree-name:hover, .qa-tree-name:focus-visible {
    background: rgba(143, 153, 168, 0.15);
  }
  .qa-tree-name[aria-pressed="true"] {
    background: rgba(45, 114, 210, 0.15);
    font-weight: 600;
  }
  .qa-facet-list {
    list-style: none;
    margin: 0;
    padding: 0;
  }
  .qa-facet-row {
    display: flex;
    align-items: center;
    gap: 6px;
    width: 100%;
    padding: 4px 6px;
    border: 0;
    border-radius: 3px;
    background: transparent;
    color: inherit;
    font: inherit;
    font-size: 13px;
    text-align: left;
    cursor: pointer;
  }
  .qa-facet-row:hover, .qa-facet-row:focus-visible {
    background: rgba(143, 153, 168, 0.15);
  }
  .qa-facet-row[aria-pressed="true"] {
    background: rgba(45, 114, 210, 0.15);
    font-weight: 600;
  }
  .qa-facet-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .qa-facet-count {
    font-size: 12px;
    font-variant-numeric: tabular-nums;
  }
  .qa-facet-note {
    margin: 4px 6px 0;
    font-size: 12px;
  }
  .qa-meta-list {
    display: flex;
    flex-direction: column;
  }
  .qa-meta-toggle {
    display: none;
    margin-left: 6px;
    border: 0;
    padding: 0;
    background: transparent;
    color: ${Colors.BLUE3};
    font: inherit;
    text-transform: none;
    letter-spacing: 0;
    cursor: pointer;
  }
  .qa-meta-values {
    list-style: none;
    margin: 0 0 6px;
    padding: 0 0 0 22px;
  }
  .qa-meta-values .${Classes.CHECKBOX} {
    margin: 2px 0;
    font-size: 13px;
  }
  .qa-meta-value {
    display: inline-flex;
    gap: 6px;
    width: calc(100% - 26px);
    vertical-align: top;
  }
  .qa-toolbar {
    display: flex;
    align-items: center;
    gap: 12px;
    flex-wrap: wrap;
  }
  .qa-toolbar .${Classes.SWITCH} {
    margin: 0;
  }
  /* the right side of the search box: the clear button or the "/" hint, then the smart search's icon, centered on one
     line. Blueprint's wrapper is as tall as what it holds: it spans the box, or the 24px hint alone sits 3px high */
  .qa-toolbar .qa-inputs-search > .${Classes.INPUT_ACTION} {
    bottom: 0;
  }
  .qa-search-actions {
    display: flex;
    align-items: center;
    gap: 4px;
    height: 100%;
    padding-right: 3px;
  }
  .qa-key-hint {
    margin: 0 6px 0 0;
  }
  /* the clear button is ours: the browser's own would show a second cross */
  .qa-inputs-search input[type="search"]::-webkit-search-cancel-button {
    display: none;
    -webkit-appearance: none;
  }
  @media (hover: none) {
    .qa-key-hint {
      display: none;
    }
  }
  /* narrow: the filters are above the grid */
  @container inputs (max-width: 640px) {
    .qa-inputs-aside {
      flex: 1 1 100%;
      min-width: 0;
      position: static;
      max-height: none;
      gap: 8px;
    }
    /* narrow: the metadata is behind its title, the grid stays in view */
    .qa-meta-list {
      display: none;
    }
    .qa-meta-open .qa-meta-list {
      display: flex;
    }
    .qa-meta-toggle {
      display: inline;
    }
    .qa-folder-tree {
      max-height: 160px;
    }
    .qa-facet-list {
      display: flex;
      flex-wrap: wrap;
      gap: 4px;
    }
    .qa-facet-row {
      width: auto;
      max-width: 100%;
      padding: 2px 8px;
      border-radius: 12px;
      box-shadow: inset 0 0 0 1px rgba(143, 153, 168, 0.35);
    }
  }
`;

// At the bottom of the screen while inputs are selected
const SelectionBar = styled.div`
  position: sticky;
  bottom: 16px;
  z-index: 5;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 8px 12px;
  border-radius: 6px;
  background: ${Colors.DARK_GRAY2};
  color: ${Colors.LIGHT_GRAY5};
  box-shadow: 0 0 0 1px rgba(17, 20, 24, 0.4), 0 8px 24px rgba(17, 20, 24, 0.35);
`;

// Above the grid when every loaded input is selected: like mail apps, offers every match
const MatchingBanner = styled.div`
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 6px 12px;
  border-radius: 4px;
  background: rgba(45, 114, 210, 0.1);
  font-size: 13px;
  text-align: center;
`;

const Guide = styled.section`
  display: flex;
  gap: 24px;
  flex-wrap: wrap;
  padding: 14px 16px;
  border-radius: 4px;
  box-shadow: inset 0 0 0 1px rgba(45, 114, 210, 0.35);
  background: rgba(45, 114, 210, 0.05);
  .qa-step {
    display: flex;
    gap: 10px;
    flex: 1 1 220px;
    min-width: 0;
    font-size: 13px;
  }
  .qa-step-number {
    flex: none;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 22px;
    height: 22px;
    border-radius: 11px;
    background: ${Colors.BLUE3};
    color: ${Colors.WHITE};
    font-size: 12px;
    font-weight: 600;
  }
`;

// "2024/night/cam0/scene_040" => "2024/nig…cam0/scene_040": the end of a path tells inputs apart
const middle = (text, max) => text.length <= max ? text : `${text.slice(0, Math.floor(max / 3))}…${text.slice(text.length - Math.ceil(max * 2 / 3) + 1)}`;

// The input a smart search looks like, by its name
const SimilarName = ({ project, id }) => {
  const { data } = useQuery(inputQuery(project, id));
  return data ? <span title={full_path(data)}>{middle(String(data.path ?? '').split('/').pop() || String(id), 32)}</span> : <>input {id}</>;
};

// Smart search ranks the inputs it has indexed: says how many of those that match aren't yet
const SmartNote = ({ smart }) => {
  if (!smart || smart.ranked >= smart.matches) return null;
  const left = smart.matches - smart.ranked;
  return <Tooltip content={`Smart search ranks the inputs the server indexed with ${smart.model}. It indexes the others in the background; those it can't make an image of (no file on the server, a format it doesn't read) are never ranked.`} placement="bottom">
    <span className={Classes.TEXT_MUTED} style={{ borderBottom: '1px dotted' }}>{left.toLocaleString('en')} {left === 1 ? 'match' : 'matches'} not indexed yet</span>
  </Tooltip>;
};

// The first time: what collections are for, in three steps
const HowItWorks = ({ onDismiss }) => <Guide aria-label="How collections work">
  <div className="qa-step"><span className="qa-step-number">1</span><div><strong>Find</strong><div className={Classes.TEXT_MUTED}>Search, or pick a folder. Press <kbd className={Classes.KEY}>/</kbd> to search. To see an input full size, double-click it or use the <Icon icon="maximize" size={12}/> button on it.</div></div></div>
  <div className="qa-step"><span className="qa-step-number">2</span><div><strong>Select</strong><div className={Classes.TEXT_MUTED}>Click, <kbd className={Classes.KEY}>Shift</kbd>+click for a range, <kbd className={Classes.KEY}>Ctrl</kbd>+click to add, then <strong>Save as collection</strong>.</div></div></div>
  <div className="qa-step"><span className="qa-step-number">3</span><div><strong>Use it</strong><div className={Classes.TEXT_MUTED}>One line in a batch file, one call in Python: everyone runs on the same inputs.</div></div></div>
  <Button variant="minimal" icon="cross" aria-label="Hide how collections work" onClick={onDismiss} style={{ alignSelf: 'flex-start', marginLeft: 'auto' }}/>
</Guide>;

// The badges of the Inputs page's tiles: its annotations (in the sets shown, or the set filtered by), its file missing
const input_badges = input => {
  const badges = [annotations_badge(input), missing_badge(input)].filter(Boolean);
  return badges.length ? <>{badges.map((badge, i) => <span key={i} style={{ marginLeft: i ? 4 : 0 }}>{badge}</span>)}</> : null;
};
export const annotations_badge = input => input?.annotations > 0
  ? <Tag round intent={Intent.PRIMARY} icon="draw" title={`${plural_number(input.annotations, 'annotation')} in the sets shown`}>{input.annotations.toLocaleString('en')}</Tag>
  : null;

// Where the inputs are: a tree of the folders of their full paths, from the folder every input is in. The arrow opens a
// folder to look at what's inside (its subfolders are asked for then, counted with the page's other filters); its name
// filters the inputs to it. Neither moves the tree: users stay where they are. Chains of single folders are skipped
// by the server (a row can be "2024/night"): users don't click through /mnt, /mnt/data...
const many_folders = 12;
const FolderNode = ({ node, depth, project, filters, opened, setOpened }) => {
  const selected = filters.folder;
  const is_selected = selected === node.folder;
  // the folder shown is in it: open, unless users closed it
  const open = opened[node.folder] ?? (in_folder(selected, node.folder) && !is_selected);
  const { data, isPending } = useQuery({ ...foldersQuery(project, filters, node.folder), enabled: open });
  const children = folder_children(node.folder, data);
  const empty = open && !isPending && children.length === 0;
  return <li>
    <div className="qa-tree-row" style={{ paddingLeft: depth * 14 }}>
      <button
        type="button" className="qa-tree-toggle" aria-expanded={open} disabled={empty}
        aria-label={`${open ? 'Hide' : 'Show'} the folders in ${node.name}`}
        title={empty ? 'No subfolders' : open ? 'Hide its folders' : 'Show its folders'}
        onClick={() => setOpened({ ...opened, [node.folder]: !open })}
      >
        <Icon icon={empty ? 'dot' : open ? 'chevron-down' : 'chevron-right'} size={12}/>
      </button>
      <button type="button" className="qa-tree-name" aria-pressed={is_selected} title={`Show the inputs in ${node.folder}`} onClick={() => node.onSelect(node.folder)}>
        <Icon icon={open ? 'folder-open' : 'folder-close'} size={12} className={Classes.TEXT_MUTED}/>
        <span className={`qa-facet-name ${Classes.MONOSPACE_TEXT}`}>{node.name}</span>
        <span className={`qa-facet-count ${Classes.TEXT_MUTED}`}>{node.count.toLocaleString('en')}</span>
      </button>
    </div>
    {open && isPending && <p className={`qa-facet-note ${Classes.SKELETON}`} style={{ marginLeft: (depth + 1) * 14 + 18 }}>folders</p>}
    {open && children.length > 0 && <ul className="qa-tree-list">
      {children.map(child => <FolderNode key={child.folder} node={{ ...child, onSelect: node.onSelect }} depth={depth + 1} project={project} filters={filters} opened={opened} setOpened={setOpened}/>)}
    </ul>}
  </li>;
};

// Its first folders are those of the page's count when no folder is picked (the same request), and stay known when one is
const Folders = ({ project, filters, setFilters }) => {
  const { data, isPending } = useQuery(foldersQuery(project, filters, ''));
  const folders = folder_children('', data);
  // where every input is: the tree's first row, which shows them all
  const root = data?.location ?? '';
  // folder => open or closed, as users chose
  const [opened, setOpened] = useState({});
  // many folders: a filter, and a tree that scrolls, so the metadata stays in view below
  const [folder_search, setFolderSearch] = useState('');
  const shown_folders = folder_search.trim()
    ? folders.filter(f => f.name.toLowerCase().includes(folder_search.trim().toLowerCase()))
    : folders;
  const onSelect = folder => setFilters({ folder });
  const copied = filters.folder || root;
  return <nav aria-label="Folders">
    <div className="qa-folder-title">
      <h2 className={`qa-facet-title ${Classes.TEXT_MUTED}`}>Folder</h2>
      {!!copied && <CopyPathButtons paths={[copied]} text="" label="Copy the folder's path" what="the folder" variant="minimal" size="small"/>}
    </div>
    {isPending
      ? <p className={Classes.SKELETON}>/data/project/folder</p>
      : <>
        {folders.length > many_folders && <InputGroup
          small type="search" leftIcon="filter" placeholder={`Filter ${folders.length.toLocaleString('en')} folders`}
          aria-label="Filter the folders" value={folder_search} onChange={e => setFolderSearch(e.target.value)}
          className="qa-folder-filter"
        />}
        <ul className="qa-tree-list qa-folder-tree">
          <li>
            <div className="qa-tree-row">
              <button type="button" className="qa-tree-name qa-tree-root" aria-pressed={!filters.folder} title={root ? `Show the inputs of every folder of ${root}` : 'Show the inputs of every folder'} onClick={() => onSelect('')}>
                <Icon icon="folder-open" size={12} className={Classes.TEXT_MUTED}/>
                <span className={`qa-facet-name ${root ? Classes.MONOSPACE_TEXT : ''}`}>{root || 'All folders'}</span>
                <span className={`qa-facet-count ${Classes.TEXT_MUTED}`}>{(data?.total ?? 0).toLocaleString('en')}</span>
              </button>
            </div>
          </li>
          {shown_folders.map(f => <FolderNode key={f.folder} node={{ ...f, onSelect }} depth={0} project={project} filters={filters} opened={opened} setOpened={setOpened}/>)}
        </ul>
        {folder_search && shown_folders.length === 0 && <p className={`qa-facet-note ${Classes.TEXT_MUTED}`}>No folder matches “{folder_search}”</p>}
        {folders.length >= 1000 && <p className={`qa-facet-note ${Classes.TEXT_MUTED}`}>The first 1,000 folders: search to find the others.</p>}
      </>}
  </nav>;
};

// Annotations: the sets (with how many inputs have annotations in each), their labels, and "with annotations"
const MAX_LABELS = 30;
const FacetRow = ({ name, count, pressed, onClick, icon, title }) => <li>
  <button type="button" className="qa-facet-row" aria-pressed={pressed} onClick={onClick} title={title}>
    {icon && <Icon icon={icon} size={12} className={Classes.TEXT_MUTED}/>}
    <span className="qa-facet-name">{name}</span>
    {count !== undefined && <span className={`qa-facet-count ${Classes.TEXT_MUTED}`}>{count.toLocaleString('en')}</span>}
  </button>
</li>;

const AnnotationFacets = ({ project, filters, setFilters, sets, labels, set_name }) => {
  const active = !!(filters.annotation_set || filters.label || filters.has_annotations);
  if (!active && sets.length === 0 && labels.length === 0) return null;
  // sets by their public id (their integer id in older links)
  const key = s => String(s.public_id ?? s.id);
  const is_filtered = s => filters.annotation_set === key(s) || filters.annotation_set === String(s.id);
  const set_listed = sets.some(is_filtered);
  const label_listed = labels.some(l => l.label === filters.label);
  return <section aria-label="Annotations" className="qa-annotation-facet">
    <h2 className={`qa-facet-title ${Classes.TEXT_MUTED}`}>Annotations <Link to={annotation_sets_path(project)} style={{ float: 'right', fontWeight: 400, textTransform: 'none', letterSpacing: 0 }} title="Whose each set is, who sees it, rename it, archive it">Manage sets</Link></h2>
    <ul className="qa-facet-list">
      <FacetRow
        icon="draw"
        name="With annotations"
        pressed={filters.has_annotations}
        title="Inputs with annotations in the sets shown"
        onClick={() => setFilters({ has_annotations: filters.has_annotations ? '' : '1' })}
      />
      {sets.map(s => <FacetRow
        key={key(s)}
        icon="folder-close"
        name={s.name}
        title={`Inputs with annotations in the set ${s.name}`}
        count={s.count}
        pressed={is_filtered(s)}
        onClick={() => setFilters({ annotation_set: is_filtered(s) ? '' : key(s) })}
      />)}
      {filters.annotation_set && !set_listed && <FacetRow icon="folder-close" name={set_name} pressed onClick={() => setFilters({ annotation_set: '' })}/>}
    </ul>
    {(labels.length > 0 || filters.label) && <>
      <h3 className={`qa-facet-title ${Classes.TEXT_MUTED}`} style={{ marginTop: 8, fontSize: 11 }}>Labels</h3>
      <ul className="qa-facet-list" aria-label="Labels">
        {labels.slice(0, MAX_LABELS).map(l => <FacetRow
          key={l.label}
          icon="tag"
          name={l.label}
          title={`Inputs with an annotation labelled ${l.label}`}
          count={l.count}
          pressed={filters.label === l.label}
          onClick={() => setFilters({ label: filters.label === l.label ? '' : l.label })}
        />)}
        {filters.label && !label_listed && <FacetRow icon="tag" name={filters.label} pressed onClick={() => setFilters({ label: '' })}/>}
      </ul>
    </>}
  </section>;
};


// Nothing has the text typed in its path, but annotations have it as their label: people search for what they see too
const max_labels_offered = 3;
const useLabelsNamed = (project, filters, enabled) => {
  const typed = filters.q.trim().toLowerCase();
  // the labels of what the other filters match
  const { data } = useQuery({ ...facetsQuery(project, { ...filters, q: '' }), enabled: enabled && !!project && !!typed });
  const found = !enabled || !typed ? [] : (data?.labels ?? []).filter(({ label }) => label.toLowerCase().includes(typed));
  // the very label first, then the most frequent
  return found.sort((a, b) => (b.label.toLowerCase() === typed) - (a.label.toLowerCase() === typed)).slice(0, max_labels_offered);
};


// The regions ticked in the viewer, once it's closed. Apart from the page: they change with each region people draw in it
const TickedRegions = ({ project }) => {
  const ticks = usePicked(project);
  if (ticks.picked.length === 0) return null;
  return <SelectionBar className={Classes.DARK}><PickedRegions project={project} ticks={ticks} style={{ display: 'contents' }}/></SelectionBar>;
};

const InputsPage = () => {
  const { project, query } = useSelected();
  const { docs_root, smart_search: smart_on_server } = useSiteConfig();
  // where people don't open the server's folders, it reaches none of their inputs: no "not on the server" filter, and
  // no "Check files", which looks for them on the server's disk
  const shared_paths = useSharedPaths();
  const filters = inputs_filters_from_query(query, { shared_paths });
  const setFilters = (changes, { replace = false } = {}) => updateSelected(changes, {
    replace,
    defaults: { ...inputs_defaults_of({ shared_paths }), meta: '', live: '1', ...no_input, ask: '', similar: '', has_annotations: '' },
  });
  const setMissing = missing => setFilters({ missing });
  const setUnreachable = unreachable => setFilters({ unreachable });
  const setOrigin = origin => setFilters({ origin });
  // the switch: live=0 when off
  const setLive = live => setFilters({ live: live ? '1' : '0' });
  const [search, onSearch] = useUrlText(filters.q, q => setFilters({ q }, { replace: true }), 300);
  // Three requests, each shown when it's there: the inputs by pages (0.1 s), how many match and where (their count and
  // folders: reads every match), and their metadata (the slowest: reads every match's JSON)
  const counts = useQuery(foldersQuery(project, filters, filters.folder));
  // smart search is on for the server, and this project (admins choose them: `smart_search` in the counts' answer)
  const smart_search = !!smart_on_server && counts.data?.smart_search !== false;
  // Smart search: where the server and the project have it, the main box asks for what the images show, and the paths
  // are searched in the box above the folders. A text asked replaces "like this input". A link that asks for it shows
  // it too (the server then says why it can't)
  const smart = is_smart(filters);
  const asking = smart_search || !!filters.ask;
  const [asked, onAsk] = useUrlText(filters.ask, ask => setFilters({ ask, similar: ask ? '' : filters.similar }, { replace: true }), 500);
  // a path typed in the smart search box: searched in the paths, with one click
  const searchPathsInstead = () => {
    setFilters({ ask: '', q: asked.trim() });
    onAsk('');
  };
  const findSimilar = input => setFilters({ similar: String(ref(input)), ask: '', ...no_input });
  const search_box = useRef(null);
  useEffect(() => {
    const onKeyDown = event => {
      if (event.key !== '/' || is_typing(event.target) || event.metaKey || event.ctrlKey || document.body.classList.contains(Classes.OVERLAY_OPEN)) return;
      event.preventDefault();
      search_box.current?.focus();
    };
    // "/" searches the inputs here, before the command palette (it opens on "/" elsewhere, and finds inputs too)
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, []);

  const facets = useQuery(facetsQuery(project, filters));
  // ...of these filters (not the previous ones', shown while the next load)
  const counted = counts.data && !counts.isPlaceholderData ? counts.data : null;
  const paged = usePagedInputs(inputsQuery(project, filters), { total: counted?.total ?? null });
  const { count, items, item_at, loadMore, isPending, error, refetch, isPlaceholderData } = paged;
  const metadata = facets.data?.metadata ?? [];
  // the folder shown: the server's, deeper than the filter when it skipped single folders
  const location = counted?.location ?? filters.folder;
  // the annotation facets come with the metadata's (facets=metadata)
  const annotation_sets = facets.data?.annotation_sets ?? [];
  const labels = facets.data?.labels ?? [];
  const filtered_set = sets => sets?.find(s => String(s.id) === filters.annotation_set || s.public_id === filters.annotation_set)?.name;
  // not in the facets when no input matches, or when it's archived
  const facet_set_name = filtered_set(annotation_sets);
  const { data: all_sets, isPending: naming_set } = useQuery({ ...annotationGroupsQuery(project, { archived: true }), enabled: !!project && !!filters.annotation_set && !facets.isPending && !facet_set_name });
  const annotation_set_name = facet_set_name ?? filtered_set(all_sets?.groups);
  const set_name = annotation_set_name ?? (naming_set ? 'a set' : "a set you don't see");
  const collections = useCollections(project);

  const [selection, setSelection] = useState(empty_selection);
  const loaded_by_id = new Map(items.map(i => [i.id, i]));
  const selected_ids = [...selection.selected.keys()];
  const selected = selected_inputs(selection, loaded_by_id);
  const selected_count = selected_ids.length;
  // the filters the list shows: "Select all matching" selects the inputs they match
  const key = filters_key(filters);
  const current_key = useRef(key);
  useEffect(() => { current_key.current = key; }, [key]);
  const matching_now = { key, filters: { q: filters.q, folder: filters.folder, database: filters.database, meta: filters.meta, recorded: filters.recorded, modified: filters.modified, live: filters.live, missing: filters.missing, unreachable: filters.unreachable, origin: filters.origin, annotation_set: filters.annotation_set, annotation_set_name, label: filters.label, has_annotations: filters.has_annotations, ask: filters.ask, similar: filters.similar } };
  const all_loaded = !!counted && !isPending && !isPlaceholderData && count > 0 && items.length >= count;
  // A selection of every input the filters match, whichever way users made it (Ctrl+A when all are loaded): says so
  const changeSelection = next => {
    if (!next.matching && all_loaded && next.selected.size === count && items.every(i => next.selected.has(i.id))) {
      return setSelection({ ...next, matching: { ...matching_now, count } });
    }
    setSelection(next);
  };
  const all_matching_selected = !!selection.matching && selection.matching.key === key && selection.matching.count === count && selected_count === count;
  const every_loaded_selected = selected_count > 0 && items.length > 0 && items.every(i => selection.selected.has(i.id));
  const too_many = count > max_collection_inputs;
  const [selecting_all, setSelectingAll] = useState(false);
  const selectAllMatching = async () => {
    const asked = key;
    setSelectingAll(true);
    try {
      const { ids, too_many: over, max } = await fetchMatchingIds(project, filters);
      // the filters changed meanwhile: that answer is for the old ones
      if (current_key.current !== asked) return;
      if (over) {
        toaster.show({ message: `These filters match more than ${max.toLocaleString('en')} inputs, the most a collection holds: narrow them.`, intent: Intent.WARNING, icon: 'filter', timeout: 6000 });
        return;
      }
      setSelection(select_matching(ids, loaded_by_id, matching_now));
    } catch (error) {
      toaster.show({ message: <>Could not select every matching input: {errorMessage(error)}</>, intent: Intent.DANGER, icon: 'error' });
    } finally {
      setSelectingAll(false);
    }
  };
  // what the dialogs prefill as the version's notes
  const provenance = selection_provenance({ count: selected_count, filters: matching_now.filters, matching: selection.matching });
  const paths_known = selected.length === selected_count;
  const [dialog, setDialog] = useState(null);
  const [guide_hidden, setGuideHidden] = useState(false);
  const [collections_open, setCollectionsOpen] = useState(false);

  // the collection's public id, or integer id
  const add_to = query.add_to !== undefined ? parse_ref(String(query.add_to)) : null;
  const add_to_collection = useQuery({ ...collectionQuery(add_to, null, project), enabled: add_to !== null });

  // the viewer: ?input=<path>
  const opened = useOpenedInput({ project, query, items, write: setFilters });
  const viewed_index = opened.index;
  // annotated in the viewer: new sets and labels are in the filters once it's closed
  const queryClient = useQueryClient();
  const viewer_open = opened.is_open;
  useEffect(() => {
    if (!viewer_open) queryClient.refetchQueries({ queryKey: ['inputs', project], type: 'active', predicate: query => query.state.isInvalidated });
  }, [viewer_open, project, queryClient]);
  usePageTitle(join_title(opened.input && input_name(opened.input), 'Inputs', project_name(project)));
  const preload = usePreloadedViewer(project, count > 0);
  const openViewer = index => {
    const input = item_at(index);
    if (input) setFilters(input_address(input), { replace: true });
  };
  const closeViewer = () => setFilters(no_input, { replace: true });

  const meta_filters = Object.entries(filters.meta);
  // the metadata keys to sort by: those that tell inputs apart
  const sorted_by = parse_meta_sort(filters.sort)?.key;
  const sort_keys = [...new Set([...metadata.filter(f => f.distinct > 1).map(f => f.key).sort((a, b) => a.localeCompare(b)), ...(sorted_by ? [sorted_by] : [])])];
  const filtered = !!(filters.q || filters.folder || filters.database || meta_filters.length || filters.recorded || filters.modified || filters.missing === 'only' || filters.unreachable === 'only' || filters.origin || filters.annotation_set || filters.label || filters.has_annotations || smart);
  const clearFilters = () => setFilters({
    q: '', folder: '', database: '', meta: '', recorded: '', modified: '', origin: '', annotation_set: '', label: '', has_annotations: '', ask: '', similar: '',
    missing: filters.missing === 'only' ? 'hide' : filters.missing,
    unreachable: filters.unreachable === 'only' ? 'hide' : filters.unreachable,
  });
  // inputs whose file the server found missing, that match the other filters (hidden by default)
  const missing_count = counted?.missing ?? 0;
  // inputs in folders the server doesn't see (hidden by default, but the viewer's home): older servers don't count them
  const offline_count = counted?.offline ?? 0;
  // inputs made from runs (exported files saved as a collection), that match the other filters: older servers don't count them
  const from_runs_count = counted?.from_runs ?? 0;
  const hidden_count = (filters.missing === 'hide' ? missing_count : 0) + (filters.unreachable === 'hide' ? offline_count : 0);
  const check = useCheckFiles(project, filters);
  // on the tiles: where the input is, from the folder shown
  const tile_meta = input => [middle(folder_from(full_path(input), location), 36), default_input_meta(input, { folder: false })].filter(Boolean).join(' · ');
  const labels_named = useLabelsNamed(project, filters, !isPending && !error && count === 0);
  // people came from a run (runInput.js): where to go back once they annotated its input. The address is written anew as inputs open: not from it
  const [from_run] = useState(() => history.location.state?.from_run);
  const show_guide = !guide_hidden && !collections.isPending && collections.list.length === 0 && count > 0;

  return <Page>
    {!!from_run && <Link data-after-viewer="" to={from_run} style={{ alignSelf: 'flex-start' }}><Icon icon="arrow-left"/> Back to the run</Link>}
    <div style={{ display: 'flex', alignItems: 'flex-end', gap: 16, flexWrap: 'wrap' }}>
      <div style={{ flex: '1 1 420px', minWidth: 0 }}>
        <h1 className={Classes.HEADING}>Inputs</h1>
        <p className={`qa-lede ${Classes.TEXT_MUTED}`}>
          Every input the runs of <strong>{project}</strong> and its subprojects used. Find the ones you need, save them as a collection, and run on it from a batch file or Python.
        </p>
      </div>
      <PopoverNext
        isOpen={collections_open}
        onInteraction={setCollectionsOpen}
        placement="bottom-end"
        content={<CollectionsPanel project={project} docs_root={docs_root} on_inputs_page onPick={() => setCollectionsOpen(false)}/>}
      >
        <Button
          icon={collections_icon}
          endIcon="caret-down"
          text={collections.list.length ? `Open a collection (${collections.list.length})` : 'Collections'}
          title={collections.list.length ? 'The collections of the project: named, versioned sets of inputs' : 'No collections yet: select inputs, then “Save as collection”'}
          aria-haspopup="menu"
          aria-expanded={collections_open}
        />
      </PopoverNext>
    </div>

    {add_to !== null && <Callout intent={Intent.PRIMARY} icon="add-to-folder" title={add_to_collection.data ? `Adding inputs to ${pretty_name(add_to_collection.data.name)}` : 'Adding inputs to a collection'}>
      Select inputs, then <strong>Add to {add_to_collection.data ? pretty_name(add_to_collection.data.name) : 'the collection'}</strong>: it saves a new version.{' '}
      {add_to_collection.data && <Link to={collection_path(project, add_to_collection.data)}>Back to the collection</Link>}
    </Callout>}

    {opened.missing && <NoSuchInput query={query} onClose={closeViewer}/>}
    {show_guide && <HowItWorks onDismiss={() => setGuideHidden(true)}/>}

    <Layout>
      <aside className="qa-inputs-aside" aria-label="Filters">
        {asking && <InputGroup
          type="search"
          leftIcon="search"
          small
          placeholder="Search paths, e.g. night street"
          aria-label="Search paths"
          value={search}
          onChange={onSearch}
          rightElement={search ? <Button variant="minimal" size="small" icon="cross" aria-label="Clear the path search" onClick={() => onSearch('')}/> : undefined}
          className="qa-inputs-search qa-path-search"
        />}
        <Folders project={project} filters={filters} setFilters={setFilters}/>
        <Dates dates={facets.data?.dates} filters={filters} setFilters={setFilters}/>
        <Metadata metadata={metadata} project={project} filters={filters} setFilters={setFilters} loading={facets.isPending} docs_root={docs_root}/>
        <AnnotationFacets project={project} filters={filters} setFilters={setFilters} sets={annotation_sets} labels={labels} set_name={set_name}/>
      </aside>

      <div className="qa-inputs-main">
        <div className="qa-toolbar">
          <InputGroup
            inputRef={search_box}
            type="search"
            leftIcon="search"
            placeholder={asking ? 'Find images by what they show, e.g. a pedestrian at night' : 'Search paths, e.g. night street'}
            aria-label={asking ? 'Smart search: what the images show' : 'Search inputs'}
            value={asking ? asked : search}
            onChange={asking ? onAsk : onSearch}
            rightElement={<div className="qa-search-actions">
              {(asking ? asked : search)
                ? <Button variant="minimal" icon="cross" aria-label="Clear the search" onClick={() => (asking ? onAsk : onSearch)('')}/>
                : <kbd className={`${Classes.KEY} qa-key-hint`} aria-hidden>/</kbd>}
              {asking && <Tooltip content="Smart search: images are found by what they show, the closest first. Search the paths above the folders." placement="bottom">
                <Icon icon="predictive-analysis" className={Classes.TEXT_MUTED} aria-hidden style={{ margin: '0 6px' }}/>
              </Tooltip>}
            </div>}
            style={{ minWidth: 0 }}
            fill
            className="qa-inputs-search"
          />
          <Switch role="switch" aria-checked={filters.live} checked={filters.live} onChange={e => setLive(e.target.checked)} label="Hide inputs whose runs were deleted"/>
          {shared_paths && <Tooltip content="Look for deleted files among the inputs that match: their inputs are hidden until the file is back." placement="bottom">
            <Button icon="search-template" text="Check files" loading={check.running} disabled={!count && !hidden_count} onClick={check.start}/>
          </Tooltip>}
        </div>

        {asking && looks_like_path(asked) && <div>
          <Button variant="minimal" size="small" icon="search" intent={Intent.PRIMARY} onClick={searchPathsInstead}
            text={<>“{middle(asked.trim(), 40)}” looks like a path: search the paths instead</>}/>
        </div>}

        <CheckFilesStatus check={check} onShowMissing={() => setMissing('only')}/>

        <div style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 13, flexWrap: 'wrap' }} aria-live="polite">
          {!counted && !(counts.isError && !isPending) ? <span className={Classes.SKELETON}>1,000 inputs</span>
            : <span><strong style={{ fontSize: 15 }}>{count.toLocaleString('en')}</strong> <span className={Classes.TEXT_MUTED}>input{count === 1 ? '' : 's'}{filtered ? ' match' : ''}</span></span>}
          {filters.ask && !asking && <Tag minimal icon="predictive-analysis" onRemove={() => setFilters({ ask: '' })} title="Ranked by smart search">showing “{filters.ask}”</Tag>}
          {filters.similar && !filters.ask && <Tag minimal icon="predictive-analysis" onRemove={() => setFilters({ similar: '' })} title="Ranked by how much they look like this input">
            like <SimilarName project={project} id={filters.similar}/>
          </Tag>}
          {smart && <SmartNote smart={counted?.smart}/>}
          {filters.folder && <Tag minimal icon="folder-close" onRemove={() => setFilters({ folder: '' })} title={`In ${filters.folder}`}>{middle(filters.folder, 40)}</Tag>}
          {filters.database && <Tag minimal icon="database" onRemove={() => setFilters({ database: '' })} title={filters.database}>{database_label(filters.database)}</Tag>}
          {filters.annotation_set && <Tag minimal icon="draw" onRemove={() => setFilters({ annotation_set: '' })} title="Inputs with annotations in this set">{set_name}</Tag>}
          {filters.label && <Tag minimal icon="tag" onRemove={() => setFilters({ label: '' })} title="Inputs with an annotation with this label">{filters.label}</Tag>}
          {filters.has_annotations && <Tag minimal icon="draw" onRemove={() => setFilters({ has_annotations: '' })} title="Inputs with annotations in the sets shown">with annotations</Tag>}
          {meta_filters.map(([key, filter]) => <Tag key={key} minimal icon="tag" onRemove={() => setFilters({ meta: stringify_meta({ ...filters.meta, [key]: [] }) })} title={describe_meta(key, filter)}>{describe_meta(key, filter)}</Tag>)}
          {date_kinds.filter(({ kind }) => filters[kind]).map(({ kind, words }) => <Tag key={kind} minimal icon="calendar" onRemove={() => setFilters({ [kind]: '' })}>{words} {describe_days(filters[kind])}</Tag>)}
          {filters.missing === 'only' && <Tag minimal icon="search" intent={Intent.WARNING} onRemove={() => setMissing('hide')} title="Only the inputs whose file the server found missing">file missing</Tag>}
          {filters.missing === 'hide' && missing_count > 0 && <Button
            variant="minimal" size="small" icon="eye-off" onClick={() => setMissing('show')}
            text={`${missing_count.toLocaleString('en')} hidden: file missing`}
            title="Their file was deleted (or moved): show them too"
          />}
          {filters.missing === 'show' && <Tag minimal icon="eye-open" onRemove={() => setMissing('hide')} title="Inputs whose file is missing are shown too">
            {missing_count > 0 ? `with ${missing_count.toLocaleString('en')} whose file is missing` : 'with those whose file is missing'}
          </Tag>}
          {filters.unreachable === 'only' && <Tag minimal icon="offline" onRemove={() => setUnreachable('hide')} title={not_on_server_why}>not on the server</Tag>}
          {filters.unreachable === 'hide' && offline_count > 0 && <Button
            variant="minimal" size="small" icon="eye-off" onClick={() => setUnreachable('show')}
            text={`${offline_count.toLocaleString('en')} hidden: not on the server`}
            title={`${not_on_server_why} Show them too`}
          />}
          {filters.unreachable === 'show' && shared_paths && <Tag minimal icon="eye-open" onRemove={() => setUnreachable('hide')} title={not_on_server_why}>
            {offline_count > 0 ? `with ${offline_count.toLocaleString('en')} not on the server` : 'with those not on the server'}
          </Tag>}
          {filters.origin === 'runs' && <Tag minimal icon="export" onRemove={() => setOrigin('')} title="Only the inputs made from runs: runs' files exported as a collection">from runs</Tag>}
          {!filters.origin && from_runs_count > 0 && <Button
            variant="minimal" size="small" icon="export" onClick={() => setOrigin('runs')}
            text={`${from_runs_count.toLocaleString('en')} from runs`}
            title="Show only the inputs made from runs: runs' files exported as a collection, each knows its run"
          />}
          {filtered && <Button variant="minimal" size="small" icon="filter-remove" text="Clear filters" onClick={clearFilters}/>}
          {count > 0 && <Button variant="minimal" size="small" text={all_loaded ? 'Select all' : `Select the ${items.length.toLocaleString('en')} shown`} onClick={() => changeSelection({ selected: new Map(items.map(i => [i.id, i])), anchor: null })} title={all_loaded ? `Selects the ${count.toLocaleString('en')} inputs (Ctrl+A in the grid)` : `Selects the ${items.length.toLocaleString('en')} inputs loaded so far (Ctrl+A in the grid)`}/>}
          {count > 0 && !all_loaded && !isPending && !!counted && (too_many
            ? <Tooltip content={`A collection holds at most ${max_collection_inputs.toLocaleString('en')} inputs: narrow the filters to select every match.`} placement="bottom">
                <AnchorButton variant="minimal" size="small" text={`Select all ${count.toLocaleString('en')} matching`} disabled/>
              </Tooltip>
            : <Button variant="minimal" size="small" text={`Select all ${count.toLocaleString('en')} matching`} loading={selecting_all} disabled={all_matching_selected} onClick={selectAllMatching} title="Selects every input these filters match, also those not loaded yet"/>)}
          {smart ? <span style={{ marginLeft: 'auto' }} className={Classes.TEXT_MUTED}>The most similar first</span> : <>
          <span style={{ marginLeft: 'auto' }} className={Classes.TEXT_MUTED}>Sort</span>
          <HTMLSelect aria-label="Sort by" minimal value={filters.sort} onChange={e => setFilters({ sort: e.target.value })} title={inputs_sorts.find(s => s.value === filters.sort)?.title}>
            {inputs_sorts.map(({ value, label, title }) => <option key={value} value={value} title={title}>{label}</option>)}
            {/* by a key of the metadata: the keys of the inputs shown, and the one of the link */}
            {sort_keys.length > 0 && <optgroup label="Metadata">
              {sort_keys.flatMap(key => [false, true].map(descending => <option key={meta_sort(key, descending)} value={meta_sort(key, descending)}>{sort_label(meta_sort(key, descending))}</option>))}
            </optgroup>}
          </HTMLSelect>
          </>}
        </div>

        {error ? <ViewError error={error} refetch={refetch} what="the inputs"/> : !isPending && count === 0 ? (filtered || filters.live === false || hidden_count > 0
          ? <NonIdealState
              icon="search"
              title={labels_named.length > 0 ? <>No path has “{filters.q.trim()}”</> : 'No inputs match'}
              // the filters are the tags above, and what's hidden the buttons below: no sentence that lists them again
              description={smart && counted?.smart ? <>None of the {plural_number(counted.smart.matches, 'matching input')} is indexed for smart search yet: the server indexes inputs in the background.</> : labels_named.length > 0 ? 'Annotations have it as their label.' : filtered ? 'Try fewer filters.' : hidden_count > 0 ? 'Every input is hidden.' : undefined}
              action={<div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', justifyContent: 'center' }}>
                {labels_named.map(({ label }) => <Button key={label} icon="tag" intent={Intent.PRIMARY} text={`Show the inputs labeled ${label}`} onClick={() => setFilters({ q: '', label })}/>)}
                {filtered && <Button icon="filter-remove" text="Clear the filters" onClick={clearFilters}/>}
                {filters.live && <Button text="Show inputs whose runs were deleted" onClick={() => setLive(false)}/>}
                {filters.missing === 'hide' && missing_count > 0 && <Button text={`Show the ${missing_count.toLocaleString('en')} whose file is missing`} onClick={() => setMissing('show')}/>}
                {filters.unreachable === 'hide' && offline_count > 0 && <Button text={`Show the ${offline_count.toLocaleString('en')} not on the server`} onClick={() => setUnreachable('show')}/>}
              </div>}
            />
          : <NonIdealState
              icon="media"
              title="No inputs yet"
              description={<>Inputs show here once runs of {project} use them, e.g. after <code>qa batch</code>, or once you add them before any run: <code>qa inputs add &lt;batch or paths&gt;</code>.{filters.live && <> Inputs whose runs were all deleted are hidden.</>}</>}
              action={filters.live ? <Button text="Show inputs whose runs were deleted" onClick={() => setLive(false)}/> : undefined}
            />)
        : <>
            {count > 0 && !all_loaded && (every_loaded_selected || all_matching_selected) && <MatchingBanner role="status">
              {all_matching_selected
                ? <><span>All <strong>{count.toLocaleString('en')}</strong> matching inputs are selected.</span>
                    <Button variant="minimal" size="small" intent={Intent.PRIMARY} text="Clear selection" onClick={() => setSelection(empty_selection)}/></>
                : too_many
                  ? <span>All {plural_number(items.length, 'loaded input')} {items.length === 1 ? 'is' : 'are'} selected. These filters match {count.toLocaleString('en')}, more than a collection holds ({max_collection_inputs.toLocaleString('en')}): narrow them to select every match.</span>
                  : <><span>All {plural_number(items.length, 'loaded input')} {items.length === 1 ? 'is' : 'are'} selected.</span>
                      <Button variant="minimal" size="small" intent={Intent.PRIMARY} loading={selecting_all} text={`Select all ${count.toLocaleString('en')} matching`} onClick={selectAllMatching}/></>}
            </MatchingBanner>}
            <InputGrid
              project={project}
              // other filters: the inputs shown stay, dimmed, until the next ones are there
              busy={isPlaceholderData}
              label={`Inputs of ${project}`}
              count={isPending ? 24 : count}
              item_at={item_at}
              loadMore={loadMore}
              selection={selection}
              onSelectionChange={changeSelection}
              onOpen={openViewer}
              onHover={preload}
              meta={tile_meta}
              badge={input_badges}
              onCheckFiles={check.running || !shared_paths ? undefined : check.start}
            />
          </>}

        {selected_count > 0 && <SelectionBar role="region" aria-label="Selection" className={Classes.DARK}>
          <strong>{plural_number(selected_count, 'input')} selected</strong>
          <Button variant="minimal" text="Clear" onClick={() => setSelection(empty_selection)}/>
          <span style={{ flex: 1 }}/>
          {paths_known
            ? <CopyPathButtons paths={selected.map(full_path)} text={selected.length === 1 ? 'Copy path' : 'Copy paths'}/>
            : <Tooltip content="Only the paths of the inputs loaded are known here: save them as a collection, then copy its paths with qa collections show." placement="top">
                <AnchorButton icon="duplicate" text="Copy paths" disabled/>
              </Tooltip>}
          {add_to !== null && add_to_collection.data
            ? <>
                <Button icon="add-to-folder" text="Another collection…" onClick={() => setDialog('add')}/>
                <WriteButton allowed={add_to_collection.data.can_edit !== false} who={who_can_write(add_to_collection.data.project ?? project)} intent={Intent.PRIMARY} icon="add" text={`Add to ${pretty_name(add_to_collection.data.name)}`} onClick={() => setDialog('add-to')}/>
              </>
            : <>
                <WriteButton allowed={collections.can_create !== false} who={who_can_create} icon="add-to-folder" text="Add to collection…" onClick={() => setDialog('add')}/>
                <WriteButton allowed={collections.can_create !== false} who={who_can_create} intent={Intent.PRIMARY} icon="floppy-disk" text="Save as collection" onClick={() => setDialog('save')}/>
              </>}
        </SelectionBar>}
        {/* ticked in the viewer: they stay when it's closed */}
        {!opened.is_open && <TickedRegions project={project}/>}
      </div>
    </Layout>

    {dialog === 'save' && <SaveCollectionDialog project={project} ids={selected_ids} inputs={selected} notes={provenance} filters={matching_now.filters} isOpen onClose={() => setDialog(null)} onSaved={() => setSelection(empty_selection)}/>}
    {(dialog === 'add' || dialog === 'add-to') && <AddToCollectionDialog project={project} ids={selected_ids} inputs={selected} notes={provenance} filters={matching_now.filters} isOpen initial={dialog === 'add-to' ? (add_to_collection.data?.id ?? add_to) : null} onClose={() => setDialog(null)}/>}

    {opened.choices && <SamePathDialog choices={opened.choices} onPick={input => setFilters(input_address(input, opened.choices.filter(other => other.id !== input.id)), { replace: true })} onClose={closeViewer}/>}
    {opened.is_open && !opened.choices && !opened.missing && (viewed_index >= 0
      ? <InputViewer
          project={project}
          count={count}
          item_at={item_at}
          loadMore={loadMore}
          index={viewed_index}
          onIndexChange={index => openViewer(index)}
          onClose={closeViewer}
          selected={selection.selected.has(item_at(viewed_index)?.id)}
          onToggleSelected={index => changeSelection(toggle_selection(selection, index, item_at))}
          context={filters.folder || undefined}
          onFindSimilar={smart_search ? findSimilar : undefined}
        />
      : (opened.input || isPending) && <InputViewer
          project={project}
          count={1}
          item_at={() => opened.input}
          index={0}
          onIndexChange={() => {}}
          onClose={closeViewer}
        />)}
  </Page>;
};

export default InputsPage;
