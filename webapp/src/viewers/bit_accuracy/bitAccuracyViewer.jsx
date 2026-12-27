import { useEffect, useMemo, useRef, useState } from "react";

import { Tree, Button, Classes, Intent, Spinner, Tag, Icon, Menu, MenuItem, Tooltip } from "@blueprintjs/core";
import { OutputViewer } from "../OutputViewer"
import { preloadMonaco } from "../../components/MonacoEditor"
import { LazyPopover } from "../../components/LazyPopover"
import { useIsDark } from "../../theme"
import { getNodeById, forEachNode, visitDepthFirst, copyNodeData, filterNodes, updateMissingFrom, humanFileSize, state_colors } from "./utils"
import { LISTING, bitAccuracyChecker, notCheckedReason, markChecked, bitAccuracySummary, withListingHash, withoutQaboardFiles } from "./checked"
import { previewTree, countStates, countFiles } from "./preview"
import { match_query, compare_data, is_same_data } from "../../utils"
import { useLabels } from "../../hooks"
import { has_viewer_options, is_readable, view_of_file, view_options_of } from "../viewOptions"


// Turns a flat file manifest into a proper tree
const to_tree = filepaths => {
  if (filepaths === undefined || filepaths === null)
    return []

  const tree = []
  const nodes = new Map() // id => node, so that we find parents quickly
  for (const [filepath, meta] of Object.entries(filepaths)) {
    const parts = filepath.split('/')
    let parent = tree
    let path = []
    for (let i = 0; i < parts.length; i++) {
      const id = parts.slice(0, i+1).join('/')
      let node = nodes.get(id)
      if (node === undefined) {
        node = {
          id,
          label: parts[i],
          path: [...path, parent.length],
          childNodes: [],
          nodeData: {...meta},
        }
        parent.push(node)
        nodes.set(id, node)
      }
      // the last node is a file
      if (i === parts.length - 1)
        node.childNodes = undefined
      parent = node.childNodes
      path = node.path
    }
  }
  return tree;
}


// Updates a node's data depending on whether it matches its counterpart in the reference tree
// NOTE: We assume the node's children have already been updateMatch'ed
// NOTE: We consider nodes absent from the reference tree match
const updateMatch = tree_reference => node => {
    const is_folder = node.childNodes !== undefined;
    if (is_folder) { // aggregate the information from the children nodes
      node.nodeData.match = node.childNodes.every(child => child.nodeData.match === undefined || child.nodeData.match);
      return;
    }
    const node_reference = getNodeById(tree_reference, node.id)
    if (node_reference === undefined)
      node.nodeData.match = true;
    else {
      const comparison = compare_data(node.id, node.nodeData, node_reference.nodeData);
      node.nodeData.match = comparison === 'same';
      node.nodeData.unknown = comparison === 'unknown';
    }
}



// Sort the children of a tree node according to their label
const sortChildren = node => {
    const is_folder = node.childNodes !== undefined;
    if (!is_folder) return;
    node.childNodes = node.childNodes.sort( (a, b) => a.label.localeCompare(b.label) )
}




const icon_style = {
  marginRight: '10px',
}

const no_hash_help = "The new or the reference run's list of files has no hash for this file, for example because the run was killed: it may be the same or not. Click the file to compare it.";

// labels: what the commit page calls the new and reference runs
const applyStyle = (has_reference, color_blind_friendly, output_new, output_ref, colors, labels, why_not_checked) => node => {
    const { match, unknown, missing_from_reference, missing_from_new, checked } = node.nodeData;
    const is_folder = node.childNodes !== undefined;
    // files that bit_accuracy.patterns don't check (and folders with only those) are greyed
    if (!checked)
      node.className = Classes.TEXT_MUTED;

    let color = colors.same;
    if (is_folder) {
      // console.log(node.id, node, !match, missing_from_new, missing_from_reference)
      if (has_reference && checked) {
        if (!match && missing_from_new && missing_from_reference) {
          color = colors.mixed;
        } else if (!match && missing_from_new) {
          color = colors.removed_and_different;
        } else if (!match && missing_from_reference) {
          color = colors.added_and_different;
        } else if (!match) {
          color = colors.different;
        } else if (missing_from_new) {
          color = colors.removed;
        } else if (missing_from_reference) {
          color = colors.added;
        } else if (unknown) {
          color = colors.unknown;
        }
      }
      node.icon = <Icon icon='folder-close' style={{color, ...icon_style}}/>;
      return;
    }

    let icon = 'document'
    if (node.id.match(/(hex|png|bmp|raw|jpg|jpeg|mp4|imgprops)$/)) {
      icon = 'media'
    } else if (node.id.match(/\.(xml|html)$/)) {
      icon = 'code'
    } else if (node.id.match(/(\.cde|set|\.yaml|\.yml)$/)) {
      icon = 'numerical'
    } else if (node.id.match(/\.(bat|sh|exe|ps1)$/)) {
      icon = 'console'
    } else if (node.id.match(/\.plotly.json$/)) {
      icon = 'timeline-line-chart'
    } else if (node.id.match(/\.(csv)$/)) {
      icon = 'th-list'
    } else if (node.id.match(/\.json$/)) {
      icon = 'database'
    }

    if (color_blind_friendly) {
      icon = 'duplicate';
      if (missing_from_reference) {
        icon = 'plus'
      } else if (missing_from_new) {
        icon = 'minus'
      } else if (unknown) {
        icon = 'help'
      } else if (!match) {
        icon = 'cross'
      }
    }

    if (!checked) {
      color = colors.not_checked;
    } else if (has_reference) {
      if (missing_from_reference) {
        color = colors.added;
      } else if (missing_from_new) {
        color = colors.removed;
      } else if (unknown) {
        color = colors.unknown;
      } else if (!match) {
        color = colors.different;
      }
    }

    node.icon = <Icon icon={icon} style={{color, ...icon_style}}/>
    let has_size = node.nodeData.st_size !== undefined && node.nodeData.st_size !== null
    let size_real = has_size ? node.nodeData.st_size.toLocaleString('en') : null
    let size_human = has_size ? humanFileSize(node.nodeData.st_size, true) : null
    
    // Create download menu for files - only show available files
    const downloadMenu = (
      <Menu>
        {output_new && !missing_from_new && (
          <MenuItem
            icon={<Icon icon="download" color={labels.colors.new.css}/>}
            text={`Download (${labels.new})`}
            onClick={() => {
              const downloadUrl = `${output_new.output_dir_url}/${node.id}`;
              window.open(downloadUrl, '_blank');
            }}
          />
        )}
        {output_ref && !missing_from_reference && (
          <MenuItem
            icon={<Icon icon="download" color={labels.colors.reference.css}/>}
            text={`Download (${labels.reference})`}
            onClick={() => {
              const downloadUrl = `${output_ref.output_dir_url}/${node.id}`;
              window.open(downloadUrl, '_blank');
            }}
          />
        )}
        {has_size && (
          <>
            <MenuItem disabled text={`Size: ${size_human} (${size_real} B)`} />
          </>
        )}
      </Menu>
    );

    // Check if any download options are available
    const hasDownloadOptions = (output_new && !missing_from_new) || (output_ref && !missing_from_reference);
    
    const sizeLabel = <span className={Classes.TEXT_MUTED}>{size_human}</span>;
    // a click on the node selects it: the menu's own clicks don't reach it
    const size = hasDownloadOptions ? (
      <span role="presentation" onClick={event => event.stopPropagation()} style={{ display: 'inline-flex' }}>
        <LazyPopover content={downloadMenu} placement="right">
          <Button
            size="small"
            variant="minimal"
            className={Classes.TEXT_MUTED}
            endIcon={<Icon icon="import" size={12} style={{ opacity: 0.6 }} />}
            aria-label={`Download ${node.id}${has_size ? `, ${size_human}` : ''}`}
            title="Download the file"
            style={{ minHeight: 0, padding: '0 4px' }}
          >
            {size_human}
          </Button>
        </LazyPopover>
      </span>
    ) : sizeLabel;
    // a commit's artifacts: what isn't in git stands out, the build made it
    const in_git = node.nodeData.in_git && <Tooltip content="The file of the commit in git, unchanged">
      <Tag minimal icon="git-branch">in git</Tag>
    </Tooltip>;
    if (checked && unknown) {
      node.secondaryLabel = <span style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
        <Tooltip content={<span style={{ display: 'block', maxWidth: 320 }}>{no_hash_help}</span>}>
          <Tag minimal icon="help">no hash</Tag>
        </Tooltip>
        {in_git}
        {size}
      </span>;
      return;
    }
    node.secondaryLabel = checked ? (in_git ? <span style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>{in_git}{size}</span> : size) : <span style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
      <Tooltip content={<span style={{ display: 'block', maxWidth: 320 }}>
        Not checked for bit-accuracy: {why_not_checked(node.id) ?? "qaboard.yaml's bit_accuracy settings skip it"}.
        Whether it differs from the reference doesn't count, like for <code>qa check-bit-accuracy</code>.
      </span>}>
        <Tag minimal>not checked</Tag>
      </Tooltip>
      {size}
    </span>;
}



// Compares the files of the new and reference outputs.
// NOTE: it modifies the trees, callers give us trees they just built from the manifests
const mergeTrees = (tree_new, tree_ref, { files_filter, show_all_files, output_new, output_ref, color_blind_friendly, bit_accuracy, colors, labels }) => {
  if (tree_new === null || tree_new === undefined)
    return { mixed: [] }

  let tree_compared = tree_new
  // find the nodes that are missing in the reference tree
  visitDepthFirst(tree_compared, updateMissingFrom(tree_ref, 'reference'))

  visitDepthFirst(tree_ref, updateMissingFrom(tree_compared, 'new'))
  visitDepthFirst(tree_ref, copyNodeData(tree_ref, tree_compared, 'missing_from_new'))
  // now need to update missing recursevely up!
  visitDepthFirst(tree_compared, updateMissingFrom(tree_compared, 'new'))

  // find match / mismatches
  visitDepthFirst(tree_compared, updateMatch(tree_ref))
  // only the files matching bit_accuracy.patterns count, like `qa check-bit-accuracy`
  markChecked(tree_compared, bitAccuracyChecker(bit_accuracy))
  const summary = bitAccuracySummary(tree_compared)

  const has_filter = !!files_filter && files_filter.length > 0;
  if (!show_all_files && !has_filter) {
    tree_compared = filterNodes(tree_compared, node => node.nodeData.differs)
  }
  if (has_filter) {
    const matcher = match_query(files_filter)
    tree_compared = filterNodes(tree_compared, node => {
      const { match, unknown } = node.nodeData;
      const state = match ? 'match' : unknown ? 'unknown' : 'diff'
      return matcher(`${state}:${node.id}`) || (node.childNodes !== undefined && node.childNodes.length > 0)
    })
  }

  // sort by alphebetical order
  forEachNode(tree_compared, sortChildren)
  // the root is a "chilNodes" array, not a real root...
  tree_compared = tree_compared.sort( (a, b) => a.label.localeCompare(b.label) )

  const has_ref = tree_ref !== null && tree_ref !== undefined
  forEachNode(tree_compared, applyStyle(has_ref, has_ref && color_blind_friendly, output_new, output_ref, colors, labels, notCheckedReason(bit_accuracy)))
  return { mixed: tree_compared, summary };
}


// What users selected and expanded, applied to a copy of the tree
const decorate = (nodes, { is_expanded, selected }) => nodes?.map(node => {
  const is_folder = node.childNodes !== undefined;
  const isExpanded = is_folder && is_expanded(node);
  return {
    ...node,
    isExpanded,
    isSelected: selected.includes(node.id),
    icon: is_folder ? <Icon {...node.icon.props} icon={isExpanded ? 'folder-open' : 'folder-close'}/> : node.icon,
    childNodes: decorate(node.childNodes, { is_expanded, selected }),
  };
})


// A row like the tree's, that shows or hides files, and says what they are: "47 more files ✕ 12 different + 35 added"
const files_row_style = { display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '2px 10px', minHeight: 30 };
const FilesRow = ({ files, text, icon, expanded, title, has_reference, colors, onClick, children }) => {
  const states = countStates(files, has_reference);
  return <div style={files_row_style}>
    <Button size="small" variant="minimal" icon={icon} aria-expanded={expanded} title={title} onClick={onClick}>
      {text}
    </Button>
    {states.map(({ state, label, icon, count }) => <span key={state} className={Classes.TEXT_MUTED} style={{ fontSize: 12, display: 'inline-flex', alignItems: 'center', gap: 4 }}>
      <Icon icon={icon} size={12} style={{ color: colors[state] }}/>{count} {label}
    </span>)}
    {children}
  </div>
};

// The rows the preview hides stay on the page for the browser's search: Ctrl+F finds them, and shows the run's files
const HiddenUntilFound = ({ rows, onFound }) => {
  const ref = useRef();
  useEffect(() => {
    const element = ref.current;
    // React only renders `hidden`: browsers that don't know "until-found" keep them hidden, like the search would
    element?.setAttribute('hidden', 'until-found');
    element?.addEventListener('beforematch', onFound);
    return () => element?.removeEventListener('beforematch', onFound);
  }, [onFound]);
  return <div ref={ref} hidden data-testid="hidden-files">
    {rows.map(node => <div key={node.id}>{node.id}</div>)}
  </div>;
};

// Why a file doesn't open like others of its name: a visualization of the project chose its viewer or its options. Its
// text is one click away. Nothing when it opens the same without the visualization.
const file_view_style = { display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '0 6px', marginTop: 5, fontSize: 12 };
const FileView = ({ view, path, as_text, onChange }) => {
  const is_text = view.type === 'text' || view.type === 'text/plain';
  if (!has_viewer_options(view) || is_text) return null;
  const name = view.label || view.name;
  return <div className={Classes.TEXT_MUTED} style={file_view_style}>
    {!as_text && !!name && <span title="The first of the project's visualizations whose path matches the file: it opens with its viewer and options">Shown as in <b>{name}</b></span>}
    {is_readable(path) && <Button size="small" variant="minimal" icon={as_text ? 'eye-open' : 'align-left'} text={as_text ? 'Show in its viewer' : 'Show as text'} onClick={() => onChange(!as_text)}/>}
  </div>;
};

const plural = (count, word) => `${count.toLocaleString('en')} ${word}${count === 1 ? '' : 's'}`;


// visualizations: the run's (qaboard.yaml's, those added...): a file that one shows opens like it does. Without them
// (e.g. a commit's artifacts), files open by their name.
const BitAccuracyViewer = props_ => {
  const { type: _type, files_loading, manifests: manifests_, visualizations, ...props } = props_;
  const manifests = useMemo(() => withListingHash(manifests_), [manifests_]);
  const { files_filter, show_all_files, hide_runs_without_files, expand_all, collapse_runs, color_blind_friendly, output_new, output_ref, config } = props_;
  const bit_accuracy = config?.bit_accuracy;
  const [selected, setSelected] = useState([]);
  // the files a visualization draws that people asked to read
  const [as_text, setAsText] = useState({});
  // folders users expanded (true) or collapsed (false)
  const [expanded, setExpanded] = useState({});
  // users asked to see all the run's files, until "Collapse runs" changes
  const [show_all, setShowAll] = useState(false);
  const [show_all_for, setShowAllFor] = useState(!!collapse_runs);
  if (show_all_for !== !!collapse_runs) {
    setShowAllFor(!!collapse_runs);
    setShowAll(false);
  }
  const is_dark = useIsDark();
  const labels = useLabels(props_.labels);

  const { mixed: tree, summary } = useMemo(() => {
    if (!manifests) return { mixed: [] };
    // QA-Board's own files (logs...) have their page, Logs: listed only when people ask for all the files
    const files = manifest => show_all_files ? manifest : withoutQaboardFiles(manifest);
    return mergeTrees(
      manifests.new ? to_tree(files(manifests.new)) : undefined,
      manifests.reference ? to_tree(files(manifests.reference)) : undefined,
      { files_filter, show_all_files, output_new, output_ref, color_blind_friendly, bit_accuracy, colors: state_colors(is_dark), labels },
    );
  }, [manifests, files_filter, show_all_files, output_new, output_ref, color_blind_friendly, bit_accuracy, is_dark, labels]);
  const { bit_accurate } = summary ?? {};

  const has_filter = !!files_filter && files_filter.length > 0;
  const contents = useMemo(() => decorate(tree, {
    is_expanded: node => expanded[node.id] ?? (!!expand_all || has_filter),
    selected,
  }), [tree, expanded, expand_all, has_filter, selected]);
  // - "Collapse runs": only what the files are, users click to see them
  // - by default: the first files, and what the others are. When users ask for more files (a filter,
  //   "Show all files", "Expand all folders", or they open a folder), they see them all.
  const mode = show_all ? 'all' : collapse_runs ? 'summary' : (has_filter || show_all_files || expand_all) ? 'all' : 'preview';
  const preview = useMemo(() => previewTree(contents, { is_expanded: node => node.isExpanded }), [contents]);
  const all_files = useMemo(() => countFiles(tree), [tree]);

  const handleNodeClick = (node, _nodePath, e) => {
    const is_folder = node.childNodes !== undefined;
    if (is_folder) return;
    const was_selected = selected.includes(node.id);
    const kept = (e.shiftKey || e.ctrlKey) ? selected : [];
    setSelected(was_selected ? kept.filter(id => id !== node.id) : [...kept, node.id]);
  };
  const showAllFiles = () => setShowAll(true);
  const handleNodeCollapse = node => setExpanded(expanded => ({ ...expanded, [node.id]: false }));
  const handleNodeExpand = node => {
    setExpanded(expanded => ({ ...expanded, [node.id]: true }));
    if (mode === 'preview') setShowAll(true);
  };

  // the list of the run's files is still loading
  if (files_loading)
    return <Spinner size={16} aria-label="Loading the files" style={{ justifyContent: 'flex-start', margin: '5px 0' }}/>

  const has_files = tree.length !== 0
  // The list of the files differs as soon as the logs do, so for nearly all runs: when it's the only difference, the run
  // still counts as one without files
  const is_hidden = hide_runs_without_files && (!has_files || (!show_all_files && !has_filter && tree.every(node => node.id === LISTING)))
  const empty_message = has_filter ? 'No file matches the filter'
    : show_all_files ? 'No files'
    : 'No differences with the reference. Choose “All files” to see them.'
  const has_reference = !!manifests?.reference;
  const colors = state_colors(is_dark);
  const row_props = { has_reference, colors };
  const is_truncated = preview.hidden_files.length > 0;
  const bit_accurate_tag = bit_accurate && <Tooltip content="All the checked files are identical to the reference">
    <Tag minimal intent={Intent.SUCCESS} icon="tick">Bit-accurate</Tag>
  </Tooltip>;
  // with "Collapse runs", it's in the files row: a run takes one line
  const files_row = has_files && collapse_runs;
  return <div className={is_hidden ? "viewer-no-files" : undefined}>
    {bit_accurate && !files_row && <div style={{ marginBottom: '5px' }}>{bit_accurate_tag}</div>}
    {!has_files && <em className={Classes.TEXT_MUTED}>{empty_message}</em>}
    {files_row && <FilesRow
      {...row_props}
      files={all_files}
      text={plural(all_files.length, 'file')}
      icon={mode === 'summary' ? 'chevron-right' : 'chevron-down'}
      expanded={mode !== 'summary'}
      title={mode === 'summary' ? "Show the files" : "Hide the files"}
      onClick={() => setShowAll(!show_all)}
    >
      {bit_accurate_tag}
    </FilesRow>}
    {has_files && mode !== 'summary' && <>
      <Tree
       contents={mode === 'preview' ? preview.nodes : contents}
       onNodeClick={handleNodeClick}
       // most files show in a text editor: load it before the click
       onNodeMouseEnter={node => { if (node.childNodes === undefined) preloadMonaco() }}
       onNodeCollapse={handleNodeCollapse}
       onNodeExpand={handleNodeExpand}
      />
      {mode === 'preview' && is_truncated && <FilesRow
        {...row_props}
        files={preview.hidden_files}
        text={plural(preview.hidden_files.length, 'more file')}
        icon="chevron-down"
        expanded={false}
        title="Show all the files"
        onClick={() => setShowAll(true)}
      />}
      {mode === 'preview' && is_truncated && <HiddenUntilFound rows={preview.hidden_rows} onFound={showAllFiles}/>}
      {show_all && !collapse_runs && !has_filter && !show_all_files && !expand_all && is_truncated && <div style={files_row_style}>
        <Button size="small" variant="minimal" icon="chevron-up" aria-expanded title="Show only the first files" onClick={() => setShowAll(false)}>
          Show fewer files
        </Button>
      </div>}
      {selected.map( filename => {
        const has_same_data = is_same_data(filename, manifests?.new?.[filename], manifests?.reference?.[filename])

        // For new side: fallback if file doesn't exist
        let filename_new = filename
        if (filename.match(/\.tiff?$/i)) {
          // TIFF clicked but doesn't exist in new - try PNG fallback
          if (!manifests?.new?.[filename]) {
            const pngPath = filename.replace(/\.tiff?$/i, '.png')
            if (manifests?.new?.[pngPath]) {
              filename_new = pngPath
            }
          }
        }

        // For ref side: fallback if file doesn't exist
        let filename_ref = filename
        if (filename.endsWith('.png')) {
          // PNG clicked but doesn't exist in ref - try TIFF then BMP
          if (!manifests?.reference?.[filename]) {
            const tiffPath = filename.replace(/\.png$/i, '.tiff')
            if (manifests?.reference?.[tiffPath]) {
              filename_ref = tiffPath
            } else {
              const bmpPath = filename.replace(/.png$/, '.bmp')
              if (manifests?.reference?.[bmpPath]) {
                filename_ref = bmpPath
              }
            }
          }
        } else if (filename.match(/\.tiff?$/i)) {
          // TIFF clicked but doesn't exist in ref - try PNG fallback
          if (!manifests?.reference?.[filename]) {
            const pngPath = filename.replace(/\.tiff?$/i, '.png')
            if (manifests?.reference?.[pngPath]) {
              filename_ref = pngPath
            }
          }
        }

        const view = view_of_file(visualizations, filename_new);
        const file_as_text = !!view && !!as_text[filename];
        const view_props = !view ? {} : file_as_text ? { type: 'text/plain' } : view_options_of(view);

        return <div key={filename}>
          {has_same_data && <Tooltip key={`same-${filename}`} content="The new and reference files have the same hash">
            <Tag style={{marginTop: "5px"}} minimal icon="duplicate">Identical to the reference</Tag>
          </Tooltip>}
          {view && <FileView view={view} path={filename_new} as_text={file_as_text} onChange={value => setAsText(as_text => ({ ...as_text, [filename]: value }))}/>}
          <OutputViewer
              key={filename}
              max_lines={30}
              {...view_props}
              manifests={manifests}
              // the page's controls win over the visualization's options, like on the run's card
              {...props}
              style={{ ...props.style, ...view_props.style }}
              path={filename_new}
              path_ref={filename_ref}
          />
        </div>
      })}
    </>}
  </div>
}


export default BitAccuracyViewer;
