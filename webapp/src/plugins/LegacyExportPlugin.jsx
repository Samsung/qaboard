import { useId, useRef, useState } from "react";

import { http, errorMessage } from "../api/http";
import { linux_to_windows, are_on_same_filesystem, extract_drive_and_folder } from '../utils'
import { useSharedPaths } from '../hooks'

import {
  Classes,
  Intent,
  Tag,
  FormGroup,
  ControlGroup,
  InputGroup,
  Button,
  PopoverNext,
  SegmentedControl,
  Tooltip,
} from "@blueprintjs/core";

import { toaster } from "../toaster"
import { track } from "../analytics"
import { Link } from "../router"
import { copyWithToast } from "../utils/clipboard"
import { useSiteConfig } from "../hooks";
import { reportUrl } from "../errors";
import { Callout } from "../components/headings";


// By default we export the files of the first visualization
const default_path = (config, path) => {
  const visualization_path = config?.outputs?.visualizations?.[0]?.path;
  // for projects using dynamic outputs
  if (visualization_path) return visualization_path.replace(/:[a-zA-Z0-9_]+/, '*');
  return path || '*.png';
};

const no_errors = [];

export const legacy_export_help = "The previous export, unchanged: same names and folders as before. It stays until the new Export does what you need.";

// The previous export (POST /api/v1/export, deprecated), kept while people move to the new one (ExportPlugin.jsx):
// scripts that read its names and folders keep working. Remove it with the older API.
// A button opens the form: its state, and the last export's paths, stay while it's closed.
// Only where people open the server's folders (useSharedPaths): it writes in a folder there, the server refuses it elsewhere.
const LegacyExportPlugin = props => useSharedPaths() ? <LegacyExport {...props}/> : null;

const LegacyExport = props => {
  const { config, batch_dir_url } = props;
  const [edited_path, setEditedPath] = useState(null);
  const [export_dir, setExportDir] = useState("");
  const [export_type, setExportType] = useState("link"); // "copy"
  const [edit_export_dir, setEditExportDir] = useState(false);
  const [is_loading, setLoading] = useState(false);
  const [result, setResult] = useState({ errors: no_errors, nb_files_exported: null });
  const { errors, nb_files_exported, nb_outputs_exported, linux_export_dir, windows_export_dir } = result;

  const path_input = useRef(null);
  const input_id = useId();
  const { support_url } = useSiteConfig();
  const feedback_url = reportUrl(support_url, {
    subject: 'Feedback on the new Export',
    body: `What do you miss in the new Export?\n\n\n--\nPage: ${window.location.href}`,
  });
  const path = edited_path ?? default_path(config, props.path);
  const batch_dir = (batch_dir_url ?? '').slice(2);
  const batch_output_fs = extract_drive_and_folder(linux_to_windows(batch_dir));
  const export_dir_is_same_fs = !!export_dir && are_on_same_filesystem(linux_to_windows(export_dir), batch_output_fs);
  // links only work on the same filesystem
  const effective_export_type = (edit_export_dir && !export_dir_is_same_fs) ? "copy" : export_type;

  const export_to_directory = () => {
    setLoading(true);
    const params = {
      path,
      project: props.project,
      ref_project: props.ref_project,
      new_commit_id: props.new_commit_id,
      ref_commit_id: props.ref_commit_id,
      batch_new: props.selected_batch_new,
      batch_ref: props.selected_batch_ref,
      filter_new: props.filter_batch_new,
      filter_ref: props.filter_batch_ref,
      export_type: effective_export_type,
      edit_export_dir: false,
      export_dir: export_dir || undefined,
    };
    // POST: it writes files, the server checks it comes from QA-Board's pages
    http.post('/api/v1/export/', undefined, { params })
      .then(({ data }) => {
        track('export_start', { export_type: effective_export_type, n_runs: data.nb_outputs, n_files: data.nb_files_exported }, { project_id: props.project });
        const windows_export_dir = linux_to_windows(data.export_dir);
        copyWithToast(windows_export_dir, { what: 'the export directory' });
        setLoading(false);
        setResult({
          linux_export_dir: data.export_dir,
          windows_export_dir,
          nb_files_exported: data.nb_files_exported,
          nb_outputs_exported: data.nb_outputs,
          errors: data.errors ?? no_errors,
          export_id: data.export_id,
        });
      })
      .catch(error => {
        const error_str = errorMessage(error);
        setLoading(false);
        setResult(result => ({ ...result, errors: [error_str] }));
        toaster.show({
          message: error_str,
          intent: Intent.DANGER,
        });
      });
  };

  
  // **/**.png => Invalid pattern: '**' can only be an entire path component
  const invalidPattern = /(?:^|\/)(\*\*(?!\/?$|\/))/;
  const path_has_invalid_globs = invalidPattern.test(path) || path.startsWith("/")
  const can_export = !path_has_invalid_globs && path.length > 0

  const form = <div style={{ padding: '15px 15px 5px', width: 'min(540px, calc(100vw - 40px))', boxSizing: 'border-box' }}>
    <Callout icon="history" style={{ marginBottom: 12 }}>
      The previous export, unchanged: your scripts that read its names and folders keep working. It stays until the
      new <strong>Export</strong> does what you need{support_url
        ? <>: <a href={feedback_url} target="_blank" rel="noopener noreferrer">tell us what's missing</a>.</>
        : ': tell your admins what\'s missing.'}
    </Callout>
    <FormGroup
      label="Files to export"
      labelFor={input_id}
      labelInfo="(glob pattern)"
      helperText={<div>
        {path_has_invalid_globs && path.startsWith('/') && <><Tag minimal intent="warning">File patterns must be relative.</Tag><br/></>}
        {path_has_invalid_globs && !path.startsWith('/') && <><Tag minimal intent="warning"><code>**</code> must be entire path components: <code>{'/**/'}</code>.</Tag><br/></>}
        Files will be exported as
          {edit_export_dir ? <SegmentedControl
            style={{
              marginLeft: "5px",
              marginRight: "5px",
              marginBottom: "5px",
              background: "none",
              boxShadow: "none",
              border: "1px solid var(--qa-border)",
              boxSizing: "border-box",
            }}
            title={export_dir_is_same_fs ? undefined : `(Hard) Links are only available when exporting to the same filesystem (${batch_output_fs}). We avoid symlinks since they are poorly supported on Windows.`}
            options={[
              {label: "link", value: "link", disabled: !export_dir_is_same_fs},
              {label: "copy", value: "copy"},
            ]}
            onValueChange={setExportType}
            value={effective_export_type}
            inline small outlined
          /> : <><span> </span><strong
                title="Hardlinks, meaning the exported file is the original file available at a different path"
                style={{"textDecoration": "underline wavy"}}
                >links</strong><span> </span></>}
        {!export_dir && <span> in a shared directory</span>}. {!edit_export_dir && <Button
          onClick={() => {
            setEditExportDir(true);
            setExportType("copy");
          }}
          size="small"
          outlined
          icon="edit"
        >Edit where</Button>}
        <br/>
        {edit_export_dir && <InputGroup
          onChange={e => setExportDir(e.target.value)}
          value={export_dir}
          placeholder={'/linux or \\windows path on the shared storage'}
        />}
        You can use <a rel="noopener noreferrer" target="_blank" href="https://docs.python.org/3/library/fnmatch.html">wildcard globs</a>, eg '*.txt' or '**/*.jpg' ('**/' matches 0 or more)
      </div>}
    >
      <ControlGroup fill>
         <InputGroup
           id={input_id}
           inputRef={path_input}
           onChange={e => setEditedPath(e.target.value)}
           onKeyDown={e => { if (e.key === 'Enter' && can_export && !is_loading) export_to_directory(); }}
           value={path}
           placeholder={'*.png'}
           intent={(path_has_invalid_globs || nb_files_exported === 0) ? "warning" : undefined}
         />
         <Button
           className={Classes.FIXED}
           intent="primary"
           disabled={!can_export}
           loading={is_loading}
           icon="download"
           onClick={export_to_directory}
         >Export</Button>
      </ControlGroup>
      {linux_export_dir && <div style={{marginTop: '10px'}}>
        <p><Tag>Windows</Tag> <code>{windows_export_dir}</code></p>
        <p><Tag>Linux</Tag> <code>{linux_export_dir}</code></p>
        {effective_export_type === "link" && nb_files_exported !== 0 && <Tag minimal intent="warning" icon="warning-sign">The files are links to the original files, not copies!</Tag>}
        {result.export_id && <p className={Classes.TEXT_MUTED} style={{ marginTop: 6 }}>
          Find your exports, their size, and delete them in <Link to="/storage/exports">Storage usage → Exports</Link>.
        </p>}
      </div>}
      {nb_files_exported !== null && <Tag
          minimal
          icon={nb_files_exported === 0 ? "warning-sign" : "tick"}
          intent={nb_files_exported === 0 ? "warning" : "success"}
        >
        {nb_files_exported} files exported from {nb_outputs_exported} runs{nb_files_exported === 0 && <span>: check files match the pattern <code>{path}</code></span>}.</Tag>}
      {errors.length > 0 && <Callout icon="issue" intent="danger" title="Errors when exporting">
        <ul>{errors.map((e, idx) => {
          return <li key={idx}><code>{e}</code></li>
        })}</ul>
        </Callout>}
    </FormGroup>
  </div>;

  return <PopoverNext content={form} placement="bottom-end" onOpened={() => path_input.current?.focus()}>
    {/* the focus comes back to the button when the popover closes: that shouldn't open the tooltip */}
    <Tooltip content={legacy_export_help} placement="top" openOnTargetFocus={false}>
      <Button variant="outlined" icon="history" text="Export (legacy)" aria-label="Export files (legacy)"/>
    </Tooltip>
  </PopoverNext>
};


export { LegacyExportPlugin };
