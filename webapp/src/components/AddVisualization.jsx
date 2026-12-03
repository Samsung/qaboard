// In the View options: add a visualization by typing its path (`:frame/output.jpg`), or pick one suggested from the
// runs' files. It's added to the view options, so a link shares it; "Copy for qaboard.yaml" makes it the project's.
// Logic: viewers/addedViews.js
import { useState } from "react";
import styled from "styled-components";
import { useQueries } from "@tanstack/react-query";
import { Button, Classes, InputGroup, Intent, Tooltip } from "@blueprintjs/core";

import { manifestQuery } from "../api/queries";
import { added_view, preview_path, suggest_views, yaml_snippet } from "../viewers/addedViews";
import { copyWithToast } from "../utils/clipboard";
import { track } from "../analytics";

// the files of this many runs are enough to suggest paths and preview them, and are already loaded by their cards
const SAMPLED_RUNS = 8;

const Small = styled.div`
  font-size: 12px;
  line-height: 16px;
  color: var(--qa-text-muted);
  margin: 4px 0;
  code { font-size: 11px; word-break: break-all; }
`;

const Suggestion = styled.li`
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  .suggestion-text { flex: 1; min-width: 0; }
  code { font-size: 11px; word-break: break-all; }
`;

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

export const AddVisualization = ({ project, views, runs, added = [], onChangeAdded, docs_root = '/' }) => {
  const [path, setPath] = useState('');
  const sampled = runs.filter(run => !!run?.output_dir_url && !run.is_pending).slice(0, SAMPLED_RUNS);
  const manifests = useQueries({
    queries: sampled.map(run => manifestQuery(run)),
    combine: results => results.map(result => result.data),
  });
  const loaded = manifests.filter(Boolean);

  const add = (view, source) => {
    onChangeAdded([...added, view]);
    track('visualization_added', { source }, { project_id: project });
  };
  const add_typed = () => {
    if (!path.trim()) return;
    add(added_view(path.trim(), undefined, views), 'typed');
    setPath('');
  };
  const preview = path.trim() ? preview_path(path.trim(), loaded) : null;
  const suggestions = suggest_views(loaded, views);

  return <div style={{ marginTop: 12 }} data-testid="add-visualization">
    <div style={{ fontWeight: 600, fontSize: 13, marginBottom: 4 }}>Add a visualization</div>
    <form onSubmit={event => { event.preventDefault(); add_typed(); }} style={{ display: 'flex', gap: 4 }}>
      <InputGroup
        size="small"
        fill
        placeholder=":frame/output.jpg"
        aria-label="Path of the files to show"
        value={path}
        onChange={event => setPath(event.target.value)}
        intent={preview?.error ? Intent.DANGER : undefined}
      />
      <Button size="small" type="submit" icon="add" text="Add" disabled={!path.trim() || !!preview?.error}/>
    </form>
    {preview && <Small aria-live="polite">
      {preview.error
        ? <>Invalid path: {preview.error}</>
        : preview.nb_files > 0
          ? <>Shows {plural(preview.nb_files, 'file')} in {preview.nb_runs} of the {plural(loaded.length, 'run')} checked, e.g. <code>{preview.examples[0]}</code></>
          : <>No file of the {plural(loaded.length, 'run')} checked matches.</>}
    </Small>}
    {!preview && <Small>
      A path in the runs' output folders. <code>:name</code> parts become options, e.g. a frame slider.{' '}
      <a href={`${docs_root}docs/visualizations`} target="_blank" rel="noopener noreferrer">Learn more</a>
    </Small>}

    {suggestions.length > 0 && <>
      <Small style={{ marginTop: 8 }}>From the runs' files:</Small>
      <ul className={Classes.LIST_UNSTYLED} style={{ margin: 0 }}>
        {suggestions.map(suggestion => <Suggestion key={suggestion.path}>
          <span className="suggestion-text" title={suggestion.examples.join('\n')}>
            <code>{suggestion.path}</code>{' '}
            <span className={Classes.TEXT_MUTED}>{suggestion.nb_runs} of {loaded.length} runs</span>
          </span>
          <Button size="small" variant="minimal" icon="add" aria-label={`Add ${suggestion.path}`} onClick={() => add(added_view(suggestion.path, suggestion.name, views), 'suggestion')}/>
        </Suggestion>)}
      </ul>
    </>}

    {added.length > 0 && <Small style={{ marginTop: 8 }}>
      {added.length === 1 ? 'The visualization you added is' : `The ${added.length} visualizations you added are`} in this page's link.{' '}
      <Tooltip content="Paste it in qaboard.yaml to show it to everyone, in every commit">
        <Button size="small" variant="minimal" icon="clipboard" text="Copy for qaboard.yaml" onClick={() => copyWithToast(yaml_snippet(added), { what: 'the visualizations' })}/>
      </Tooltip>
    </Small>}
  </div>;
};
