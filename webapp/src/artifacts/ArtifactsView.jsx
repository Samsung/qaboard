// The Artifacts view of the commit page: what `qa save-artifacts` saved for the commit, compared with the reference's.
// One tree with the files of all the groups, or of one. People come here to see what the runs QA-Board starts will use,
// and why one misses a file: it says what artifacts are for, and how to save them (<SaveThem>).
import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import {
  AnchorButton,
  Classes,
  Button,
  Tag,
  Switch,
  HTMLSelect,
  InputGroup,
  Intent,
  SegmentedControl,
  Spinner,
} from "@blueprintjs/core";

import { errorMessage, errorStatus, isRetryable } from "../api/http";
import { artifactsQuery } from "../api/queries";
import { bit_accuracy_help, humanFileSize } from "../viewers/bit_accuracy/utils";
import { OutputViewer } from "../viewers/OutputViewer";
import { useSelected, updateSelected } from "../routing/selection";
import { useSiteConfig } from "../hooks/server";
import { useUrlText } from "../hooks/useUrlText";
import { CopyFolderButton } from "../components/logs/DirectoryActions";
import { CodeBlock } from "../components/CodeBlock";
import { Callout } from "../components/headings";
import { Details, NonIdealState } from "../components/states";
import { artifact_groups, artifacts_definition, compare_files, comparison_text, files_text, says_in_git, select_files, total_size } from "./artifacts";

// The value of input events, or the value itself
const event_value = e => (e?.target && e.target.value !== undefined) ? e.target.value : e;


const every_group = '';
// Beyond, the groups don't fit on a line
const max_buttons = 6;
const fake_output = { is_failed: false, is_running: false, is_pending: false, metrics: {} };
const link_style = { background: 'none', border: 0, padding: 0, font: 'inherit', color: 'var(--qa-link)', cursor: 'pointer' };
const toolbar_style = { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px 20px', margin: '15px 0' };

// The options are in the URL. `params_artifact`: the group shown
export const ArtifactsView = ({ project, ref_project, new_commit, ref_commit, config }) => {
  const { query } = useSelected();
  const { docs_root } = useSiteConfig();
  const new_artifacts = useQuery(artifactsQuery(project, new_commit?.id));
  const ref_artifacts = useQuery(artifactsQuery(ref_project ?? project, ref_commit?.id));
  const artifacts = new_artifacts.data;

  const groups = useMemo(() => artifact_groups(artifacts, config), [artifacts, config]);
  // links to a group that's gone show everything
  const group = groups.some(({ id }) => id === query.params_artifact) ? query.params_artifact : every_group;
  const hide_in_git = query.params_hide_in_git === 'true';
  const manifests = useMemo(() => {
    const reference = select_files(ref_artifacts.data, { group, hide_in_git });
    return {
      new: select_files(artifacts, { group, hide_in_git }),
      // without artifacts to compare with, files aren't "added"
      reference: Object.keys(ref_artifacts.data?.files ?? {}).length > 0 ? reference : undefined,
    };
  }, [artifacts, ref_artifacts.data, group, hide_in_git]);
  const comparison = useMemo(() => manifests.reference && compare_files(manifests.new, manifests.reference), [manifests]);

  // The files that differ are what people look for. When none does, what was saved
  const nothing_differs = !comparison || comparison.differ + comparison.unknown === 0;
  const url_defaults = { params_artifact: every_group, params_show_all_files: nothing_differs, params_hide_in_git: false, params_expand_all: true, params_color_blind_friendly: false, params_files_filter: '' };
  const show_all_files = query.params_show_all_files === undefined ? nothing_differs : query.params_show_all_files === 'true';
  const expand_all = query.params_expand_all !== 'false';
  const color_blind_friendly = query.params_color_blind_friendly === 'true';
  const files_filter = query.params_files_filter || '';

  const update = attribute_url => e => updateSelected({ [attribute_url]: event_value(e) }, { defaults: url_defaults });
  const toggle = (attribute_url, value) => () => update(attribute_url)(!value);
  const [files_filter_text, onFilesFilterChange] = useUrlText(files_filter, value => updateSelected({ params_files_filter: value }, { replace: true, defaults: url_defaults }));

  if (new_commit === null || new_commit === undefined)
    return <span />;
  if (new_artifacts.error)
    return <CannotList error={new_artifacts.error} refetch={new_artifacts.refetch}/>;
  if (!artifacts || ref_artifacts.isLoading)
    return <Spinner aria-label="Loading the artifacts" style={{ margin: '20px' }}/>;

  const problems = artifacts.problems?.length > 0 && <Callout intent={Intent.WARNING} icon="warning-sign" title="Some artifacts can't be listed" style={{ marginBottom: 15 }}>
    <ul className={Classes.LIST} style={{ overflowWrap: 'anywhere' }}>{artifacts.problems.map(problem => <li key={problem}>{problem}</li>)}</ul>
  </Callout>;
  const count = Object.keys(artifacts.files).length;
  if (count === 0)
    return <div>
      {problems || <NonIdealState
        icon="box"
        title={artifacts.deleted ? "This commit's artifacts were deleted" : "No artifacts were saved for this commit"}
        description={<p>
          Artifacts are {artifacts_definition}. QA-Board uses them to redo runs, and to run tests or a tuning from the web app.
        </p>}
      />}
      <SaveThem config={config} docs_root={docs_root}/>
    </div>;

  const nb_files = Object.keys(manifests.new).length;
  const options = [{ value: every_group, label: `All (${count})` }, ...groups.map(({ id, label, count }) => ({ value: id, label: `${label} (${count})` }))];
  const saved_at = artifacts.saved_at && new Date(artifacts.saved_at).toLocaleString('en', { dateStyle: 'medium', timeStyle: 'short' });
  const { user_name, trusted } = artifacts.sent_by ?? {};

  return <div>
    <p>
      Artifacts are {artifacts_definition}. QA-Board uses them to redo runs,
      and to <button type="button" style={link_style} onClick={() => updateSelected({ selected_views: 'tuning' })}>run tests or a tuning</button> from the web app.
    </p>
    {problems}
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8 }} data-testid="artifacts-summary">
      <Tag minimal>{files_text(nb_files)}, {humanFileSize(total_size(manifests.new), true)}</Tag>
      {comparison && <Tag minimal intent={nothing_differs ? Intent.SUCCESS : Intent.WARNING}>{comparison_text(comparison)}</Tag>}
      {!comparison && ref_commit?.id && <span className={Classes.TEXT_MUTED}>The reference has no artifacts to compare with</span>}
      {saved_at && <span className={Classes.TEXT_MUTED}>
        Last saved {saved_at}{user_name && <> by {user_name}{!trusted && ", not the project's CI nor an owner"}</>}
      </span>}
    </div>

    <div style={toolbar_style}>
      {options.length > max_buttons + 1
        ? <HTMLSelect aria-label="Group of artifacts" value={group} onChange={update('params_artifact')} options={options}/>
        : <SegmentedControl aria-label="Group of artifacts" size="small" value={group} onValueChange={update('params_artifact')} options={options}/>}
      <InputGroup
        value={files_filter_text}
        placeholder="Filter by path"
        aria-label="Only show files matching"
        onChange={onFilesFilterChange}
        type="text"
        size="small"
        leftIcon="filter"
        rightElement={files_filter_text ? <Button size="small" variant="minimal" icon="cross" aria-label="Clear the filter" onClick={() => onFilesFilterChange('')}/> : undefined}
      />
      <Switch label="Show all files" checked={show_all_files} onChange={toggle('params_show_all_files', show_all_files)} style={{ margin: 0 }} title="Otherwise only added, removed or changed files"/>
      {(hide_in_git || says_in_git(artifacts.files)) && <Switch label="Hide files in git" checked={hide_in_git} onChange={toggle('params_hide_in_git', hide_in_git)} style={{ margin: 0 }} title="Leaves what the build made, or what was changed since the commit"/>}
      <Switch label="Expand all folders" checked={expand_all} onChange={toggle('params_expand_all', expand_all)} style={{ margin: 0 }}/>
      <Switch label="Color-blind friendly" checked={color_blind_friendly} onChange={toggle('params_color_blind_friendly', color_blind_friendly)} style={{ margin: 0 }}/>
      <span style={{ marginLeft: 'auto' }}>{bit_accuracy_help}</span>
    </div>

    {nb_files === 0 && !manifests.reference
      ? <p className={Classes.TEXT_MUTED}>{group && !hide_in_git
          ? <>No files: nothing matched <code>{group}</code>'s patterns in <em>qaboard.yaml</em> when the artifacts were saved. Was it before the build?</>
          : "No files: all of them are in git."}</p>
      : <OutputViewer
          key="bit-accuracy"
          type="files/bit-accuracy"
          output_new={{ ...fake_output, output_dir_url: new_commit.repo_artifacts_url }}
          output_ref={!!ref_commit && { ...fake_output, output_dir_url: ref_commit.repo_artifacts_url }}
          manifests={manifests}
          show_all_files={show_all_files}
          expand_all={expand_all}
          files_filter={files_filter}
          color_blind_friendly={color_blind_friendly}
        />}

    {new_commit.artifacts_url && <div style={{ margin: '10px 0' }}>
      <CopyFolderButton text url={new_commit.artifacts_url} what="the commit's artifacts" style={{ marginRight: 10 }} className={Classes.TEXT_MUTED}/>
      <AnchorButton rel="noopener noreferrer" target="_blank" href={new_commit.artifacts_url} className={Classes.TEXT_MUTED} icon="folder-shared-open">
        View in browser
      </AnchorButton>
    </div>}
    <Details summary="Update them, or save them in your CI"><SaveThem config={config} docs_root={docs_root}/></Details>
  </div>;
};


const yaml_example = `artifacts:
  build:
    glob: build/*
  models:
    glob: models/*.onnx`;
const ci_example = `make                # your build
qa save-artifacts   # after the build
qa batch ci         # your tests`;

// How to save artifacts: which files, then when
const SaveThem = ({ config, docs_root }) => {
  const declared = Object.keys(config?.artifacts ?? {});
  return <div style={{ maxWidth: 640, margin: '0 auto', textAlign: 'left' }} data-testid="save-artifacts-help">
    {declared.length === 0
      ? <>
          <p>1. List the files your runs need in <em>qaboard.yaml</em>, by groups with the names you like:</p>
          <CodeBlock language="yaml" code={yaml_example}/>
        </>
      : <p>1. <em>qaboard.yaml</em> lists them under <code>artifacts</code>: {declared.map((name, i) => <span key={name}>{i > 0 && ', '}<code>{name}</code></span>)}.</p>}
    <p style={{ marginTop: 10 }}>2. In your CI, save them once they are built:</p>
    <CodeBlock language="shell" code={ci_example}/>
    <p style={{ marginTop: 10 }}>
      <em>qaboard.yaml</em>, the lists of tests and the metrics file are always saved with them. To replace files, run <code>qa save-artifacts</code> again
      from a checkout of the commit{declared.length > 0 && <>, or <code>qa save-artifacts {declared[0]}</code> for one group</>}.{' '}
      <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/storage/artifacts`}>Learn more</a>
    </p>
  </div>;
};


// Why the server doesn't list the commit's artifacts. Its raw answer goes in the Details
const CannotList = ({ error, refetch }) => {
  const status = errorStatus(error);
  const [icon, title, description] = status === 401 ? ['lock', "Sign in to see the artifacts", "This project's files are shown to signed-in users only."]
    : status === 403 ? ['lock', "You don't have access to this commit's artifacts", "Ask the project's owners for access."]
    : status === 404 ? ['search', "QA-Board doesn't know this commit", "It has no results in this project yet."]
    : ['error', "Could not load the artifacts", "The server or its storage didn't answer as expected."];
  return <NonIdealState
    icon={icon}
    title={title}
    description={<>
      <p>{description}</p>
      <Details><p><code>{errorMessage(error)}</code></p></Details>
    </>}
    action={isRetryable(error) ? <Button icon="refresh" text="Retry" onClick={() => refetch()}/> : undefined}
  />;
};
