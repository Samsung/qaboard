import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import {
  AnchorButton,
  Classes,
  Button,
  Tag,
  FormGroup,
  Switch,
  InputGroup,
  SegmentedControl,
  Spinner,
} from "@blueprintjs/core";

import { errorMessage, errorStatus, isRetryable } from "../api/http";
import { fileQuery } from "../api/queries";
import { bit_accuracy_help, humanFileSize } from "../viewers/bit_accuracy/utils";
import { event_value } from "../utils";
import { OutputViewer } from "../viewers/OutputViewer";
import { useSelected, useSiteConfig, useUrlText, updateSelected } from "../hooks";
import { hasPathMappings } from "../utils/paths";
import { copyDirectory } from "./logs/DirectoryActions";
import { Callout } from "./headings";
import { Details, NonIdealState } from "./states";


// The list of files in a commit's artifacts
const useManifest = url => useQuery(fileQuery(url));

const manifest_url = (commit, artifact) => commit?.artifacts_url ? `${commit.artifacts_url}/manifests/${artifact}.json` : undefined;


// Values that don't need to be in the URL
const url_defaults = { params_artifact: 'configurations', params_show_all_files: false, params_expand_all: true, params_color_blind_friendly: false, params_files_filter: '' };

// Compares the artifacts (e.g. configuration files) of the new and reference commits.
// The options are in the URL.
const CommitParameters = ({ new_commit, ref_commit, config }) => {
  const { query } = useSelected();
  const { docs_root } = useSiteConfig();
  const artifact = query.params_artifact || 'configurations';
  const show_all_files = query.params_show_all_files === 'true';
  const expand_all = query.params_expand_all !== 'false';
  const color_blind_friendly = query.params_color_blind_friendly === 'true';
  const files_filter = query.params_files_filter || '';

  const update = attribute_url => e => updateSelected({ [attribute_url]: event_value(e) }, { defaults: url_defaults });
  const toggle = (attribute_url, value) => () => update(attribute_url)(!value);
  const [files_filter_text, onFilesFilterChange] = useUrlText(files_filter, value => updateSelected({ params_files_filter: value }, { replace: true, defaults: url_defaults }));

  const new_manifest = useManifest(manifest_url(new_commit, artifact));
  const ref_manifest = useManifest(manifest_url(ref_commit, artifact));
  const manifests = useMemo(
    () => ({ new: new_manifest.data, reference: ref_manifest.data }),
    [new_manifest.data, ref_manifest.data],
  );
  const storage = useMemo(
    () => Object.values(new_manifest.data ?? {}).reduce((total, f) => total + (f.st_size ?? 0), 0),
    [new_manifest.data],
  );
  const error = { new: new_manifest.error, reference: ref_manifest.error };
  const is_loaded = !!new_commit?.artifacts_url && !new_manifest.isLoading && !ref_manifest.isLoading;

  if (new_commit === null || new_commit === undefined)
    return <span />;
  const artifacts_docs = <a target="_blank" rel="noopener noreferrer" href={`${docs_root}docs/storage/artifacts`}>Learn more</a>;
  if (!new_commit.artifacts_url)
    return new_commit.is_loaded
      ? <NonIdealState
          icon="folder-open"
          title="No artifacts were saved for this commit"
          description={<p>Run <code>qa save-artifacts</code> in your CI to compare the commits' builds and configurations here. {artifacts_docs}.</p>}
        />
      : <Spinner style={{ margin: '20px' }}/>;

  const artifacts = Object.keys(config.artifacts || {})

  const artifact_picker = artifacts.length > 0 && <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '15px' }}>
    <span>Artifacts</span>
    <SegmentedControl
      aria-label="Artifacts"
      size="small"
      value={artifact}
      onValueChange={update('params_artifact')}
      options={artifacts.map(name => ({ value: name, label: name }))}
    />
  </div>;

  const path_buttons = <>
    {/* without path mappings, Windows paths would only have flipped slashes */}
    {hasPathMappings() && <Button style={{margin: '10px'}} className={Classes.TEXT_MUTED} icon="duplicate" onClick={() => copyDirectory(new_commit.artifacts_url, { windows: true })}>
      Copy path <Tag minimal>windows</Tag>
    </Button>}
    <Button style={{margin: '10px'}} className={Classes.TEXT_MUTED} icon="duplicate" onClick={() => copyDirectory(new_commit.artifacts_url)}>
      Copy path {hasPathMappings() && <Tag minimal>linux</Tag>}
    </Button>
    <AnchorButton rel="noopener noreferrer" target="_blank" href={new_commit.artifacts_url} style={{margin: '10px'}} className={Classes.TEXT_MUTED} icon="folder-shared-open">
      View in browser
    </AnchorButton>
  </>;

  // The commit's list of artifacts can't be read: only that, and what to do. There is nothing to filter or compare.
  if (error.new)
    return <div>
      {artifact_picker}
      <ArtifactsMissing
        artifact={artifact}
        error={error.new}
        refetch={new_manifest.refetch}
        url={manifest_url(new_commit, artifact)}
        docs={artifacts_docs}
        path_buttons={path_buttons}
      />
    </div>;

  const help_text = <>
    <p>
      Configurations are defined in your <strong>qaboard.yaml</strong>, eg as <code>artifacts.configurations</code>.
      {artifacts.length === 0 && <><br/>Declare other <code>artifacts</code> in <em>qaboard.yaml</em> to explore them here. {artifacts_docs}.</>}
    </p>
    {artifact_picker}
  </>

  const fake_output = {is_failed: false, is_running: false, is_pending: false, metrics: {}}
  const viewer = !is_loaded ? <Spinner style={{ margin: '20px' }}/> : <>
    <Tag>Total: {humanFileSize(storage, true)}</Tag>
    <OutputViewer
      key="bit-accuracy"
      type="files/bit-accuracy"
      output_new={{...fake_output, output_dir_url: new_commit.repo_artifacts_url}}
      output_ref={!!ref_commit && {...fake_output, output_dir_url: ref_commit.repo_artifacts_url}}
      manifests={manifests}
      show_all_files={show_all_files}
      expand_all={expand_all}
      files_filter={files_filter}
      color_blind_friendly={color_blind_friendly}
    />
  </>


  const forms = <Callout style={{marginBottom: '20px', display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr)) auto', columnGap: '24px', alignItems: 'start'}}>
      <FormGroup
        labelFor="show-all-files"
        helperText="By default the only files shown are those that are different/added/removed."
        style={{ marginBottom: 0 }}
      >
        <Switch
          id="show-all-files"
          label="Show all files"
          checked={show_all_files}
          onChange={toggle('params_show_all_files', show_all_files)}
        />
      </FormGroup>
      <FormGroup
        labelFor="expand-all"
        style={{ marginBottom: 0 }}
      >
        <Switch
          id="expand-all"
          label="Expand all folders"
          checked={expand_all}
          onChange={toggle('params_expand_all', expand_all)}
        />
        <Switch
          label="Color-blind friendly"
          checked={color_blind_friendly}
          onChange={toggle('params_color_blind_friendly', color_blind_friendly)}
        />
      </FormGroup>
      <FormGroup
        labelFor="files-filter"
        helperText="Only show files matching"
        style={{ marginBottom: 0 }}
      >
        <InputGroup
          id="files-filter"
          value={files_filter_text}
          placeholder="Filter by path"
          onChange={onFilesFilterChange}
          type="text"
          leftIcon="filter"
          rightElement={files_filter_text ? <Button size="small" variant="minimal" icon="cross" aria-label="Clear the filter" onClick={() => onFilesFilterChange('')}/> : undefined}
        />
      </FormGroup>
      <span>{bit_accuracy_help}</span>
  </Callout>

  return <div>
    {help_text}
    {forms}
    {viewer}
    <div style={{margin: '10px'}}>{path_buttons}</div>
  </div>
};


// Why the commit's list of artifacts (its manifest, written by `qa save-artifacts`) can't be read, by the server's
// answer. nginx answers 404 for a file that isn't there (snippets/qaboard-files-server.conf), 401/403 when the files
// of a restricted project need a sign-in or an access, 5xx when the storage fails. A 403 is also what a server answers
// for a folder it doesn't serve (e.g. scripts/dev.py's proxy: "outside the served roots"). The raw answer and the path
// go in the Details: they are for admins.
const ArtifactsMissing = ({ artifact, error, refetch, url, docs, path_buttons }) => {
  const status = errorStatus(error);
  let icon, title, description;
  if (status === 404) {
    icon = 'folder-open';
    title = `No ${artifact} were saved for this commit`;
    description = <p>
      Save them with <code>qa save-artifacts</code> in the commit's CI, or from a checkout of the commit: it copies
      the files listed under <code>artifacts</code> in <em>qaboard.yaml</em>. {docs}.
    </p>;
  } else if (status === 401) {
    icon = 'lock';
    title = `Sign in to see the ${artifact}`;
    description = <p>This project's files are shown to signed-in users only.</p>;
  } else if (status === 403) {
    icon = 'lock';
    title = `QA-Board can't read this commit's ${artifact}`;
    description = <p>
      The server refused to send them: you may not have access to this project's files, or the server doesn't serve
      the storage they are in. Ask the server's administrators, with the details below.
    </p>;
  } else {
    icon = 'error';
    title = `Could not load the ${artifact}`;
    description = <p>The server or its storage didn't answer as expected.</p>;
  }
  return <NonIdealState
    icon={icon}
    title={title}
    description={<>
      {description}
      <Details>
        <p><code>{errorMessage(error)}</code></p>
        <p className={Classes.TEXT_MUTED}>Read from <code>{url}</code></p>
        {path_buttons}
      </Details>
    </>}
    action={refetch && isRetryable(error) ? <Button icon="refresh" text="Retry" onClick={() => refetch()}/> : undefined}
  />;
};

export { CommitParameters };
