import { createContext, use, useState } from "react";
import {
  Alert,
  AnchorButton,
  Classes,
  Tag,
  Menu,
  MenuItem,
  MenuDivider,
  PopoverNext,
  Intent,
  Tooltip,
  Button,
} from "@blueprintjs/core";

import { http, errorMessage, isAbort, isArtifactsError } from "../api/http";
import { useRefreshCommit } from "../hooks/commits";
import { useSharedPaths, useSiteConfig, useUser } from "../hooks/server";
import { LoginMenuItem } from "./authentication/login";
import { useBatchSituation } from "../batches/batchSituation";
import { BatchesUnavailableMenuItem } from "../batches/BatchesUnavailable";
import { run_ref } from "../utils/runFilters";
import { folder_url, hasPathMappings, run_file_url } from '../utils/paths'
import { toaster } from "../toaster"
import { track } from "../telemetry/analytics"
import { CopyFolderMenuItems, CopyFolderButton, directoryPath } from "./logs/DirectoryActions"
import { hidden_keys } from "../configurations/tokens"
import { ConfigurationsTags, ConfigurationDiff } from "../configurations/ConfigurationsTags"
import { RunInfoMenuItems } from "./RunInfoMenu"
import { ScrollingMenu, inside_window } from "./ScrollingMenu"
import { annotates_input } from "../inputs/runInput"
import { AttemptTag } from "./AttemptTag"
import { FilesMissingTag } from "./FilesMissing"
import { RegionNotReadTag } from "./RegionNotRead"
import { LocalChangesTag } from "./LocalChanges/LocalChangesTag"
import { ran_local_changes, redo_local_note } from "./LocalChanges/localChanges"
import { LazyPopover } from "./LazyPopover"
import { runName, without_steps } from "../utils/runName"
import { open_simulation } from "../simulation/request"
import { area_change, region_words, is_region } from "../utils/runArea"
import { annotations_change, why_not_compared } from "../utils/annotationsChange"
import { PickReferenceMenuItem } from "../matching/PickReferenceMenuItem"
import { started_from_code } from "../viewers/runView"


const style_skeleton = {
  borderRadius: '2px',
  boxShadow: 'none !important',
  borderColor: 'rgba(206, 217, 224, 0.2) !important',
  background: 'rgba(206, 217, 224, 0.2)',
  backgroundClip: 'padding-box !important',
  animation: '1000ms linear infinite alternate skeleton-glow',
}


const PlatformTag = ({ platform, inverted }) => {
  if (platform === undefined || platform === null || platform === 'linux') return <span />
  return <Tag round minimal={!inverted} title="Platform the run used" style={{ marginRight: '5px', marginLeft: '5px' }}>@{platform}</Tag>
}

const MismatchTag = ({text, what, explanation}) => {
  return <div>
    <Tooltip content={<div>
        <h3>The reference run differs. Its {what}:</h3>
        <p>{explanation}</p>
      </div>}
    >
      <Tag intent={Intent.WARNING} icon="not-equal-to" style={{ verticalAlign: 'baseline', marginLeft: "4px" }}>{text}</Tag>
    </Tooltip>
  </div>
}

// Configurations are long: a click shows how they differ, like `git diff`. With the tuning parameters, settings like the others.
const ConfigMismatchTag = ({ configurations, tuning, mismatch }) => <div>
  <PopoverNext placement="bottom" popupKind="dialog" content={
    <ConfigurationDiff configurations={configurations} tuning={tuning} mismatch={mismatch} />
  }>
    <Tag intent={Intent.WARNING} icon="not-equal-to" rightIcon="caret-down" interactive title="How the reference run's settings differ" style={{ verticalAlign: 'baseline', marginLeft: "4px" }}>Config</Tag>
  </PopoverNext>
</div>

// `configurations` and `tuning` are the run's: the mismatch has its reference's
// `input`: whether to say the input differs (run cards say it with ReferenceMatchTag, and why)
// `config`: whether to say that the settings differ. Not for runs started from code: trying others is their point, and the
// tags next to it show each change
const MismatchTags = ({mismatch, configurations, tuning, input = true, config = true}) => {
  if (mismatch===null || mismatch===undefined)
    return <span/>
  const { platform } = mismatch;
  const test_input_path = input && mismatch.test_input_path;
  const other_config = config && (mismatch.configurations || mismatch.extra_parameters);
  const other_area = area_change(mismatch);
  if (!test_input_path && !platform && !other_config && !other_area)
    return <span/>
  return <div>
    {test_input_path  && <MismatchTag text="Input" what="input" explanation={test_input_path} />}
    {other_area && <MismatchTag text={other_area.charAt(0).toUpperCase() + other_area.slice(1)} what="area" explanation={is_region(mismatch.region) ? region_words(mismatch.region) : 'the whole input'} />}
    {other_config && <ConfigMismatchTag configurations={configurations} tuning={tuning} mismatch={mismatch} />}
    {platform         && <MismatchTag text="Platform" what="platform" explanation={<PlatformTag inverted platform={platform} />} />}
  </div>
}


// The runs didn't get the same annotations: people changed them, or their batches ask for others
const AnnotationsChangedTag = ({ output, output_ref, mismatch = output?.reference_mismatch }) => {
  // when it was redrawn, that's what it says
  const change = area_change(mismatch) ? null : annotations_change(output, output_ref);
  if (!change) return null;
  const { tag, why, advice } = why_not_compared(change);
  return <div>
    <Tooltip content={<div>
      <h3>{why}.</h3>
      <p>Their numbers aren't compared: the same code would give others. {advice}.</p>
    </div>}>
      <Tag intent={Intent.WARNING} icon="not-equal-to" style={{ verticalAlign: 'baseline', marginLeft: "4px" }}>{tag}</Tag>
    </Tooltip>
  </div>;
};

const RunBadges = ({output}) => {
  return (output.params?.badges ?? []).map( (badge, idx) => {
      return <span key={idx} style={{marginRight: '5px'}}>
        <RunBadge badge={badge} key={idx}/>
      </span>
  })
}
// What a metric that isn't a number says: a string, a rich metric's text, else its JSON
const badge_text = badge => badge?.text ?? (typeof badge === "string" ? badge : JSON.stringify(badge));

const RunBadge = ({badge}) => {
  const tag = <Tag
    icon={badge.icon}
    minimal={badge.minimal}
    large={badge.large}
    rightIcon={badge.href && "share"}
    style={badge.style}
    intent={badge.intent}>
      {badge_text(badge)}
  </Tag>
  return <>{!!badge.href ? <a rel="noopener noreferrer" target="_blank" href={badge.href}>
    {tag}
    </a> : tag}
  </>
}



// What users can do with a run: redo it, mark it as failed, delete it...
// `children`: menu items shown before the actions, e.g. what we know about the run (see RunInfoMenu)
// A page that lists runs its own way says how to delete one: `onDelete(output, { soft })` opens its confirmation
export const RunDeletionContext = createContext(null)

const RunActionsMenu = ({ output, project, commit, children }) => {
  const { is_logged, user_name } = useUser()
  const onDelete = use(RunDeletionContext)
  // developers can delete anyone's runs: the confirmation says whose it is
  const ran_by = output.data?.user
  const others = !!ran_by && !!user_name && ran_by !== user_name
  const [waiting, setWaiting] = useState(false)
  // deletes need confirming: 'delete' or 'delete-files', and redoing a run that ran local changes: 'redo'
  const [confirming, setConfirming] = useState(null)
  const refreshCommit = useRefreshCommit()
  // whether anything can redo the run from here: if not, the menu says why
  const redo_situation = useBatchSituation(project, { redo: true, commit })
  const { id, deleted, is_pending } = output
  // the server takes both ids, links and calls name runs by their public id
  const ref = run_ref(output)
  const name = runName(output)
  const refresh = () => refreshCommit(project, commit.id)
  const act = (request, requested, done) => {
    const key = `run-action-${id}`
    setWaiting(true)
    toaster.show({message: requested, icon: 'time'}, key);
    request()
      .then(response => {
        toaster.show({message: done, intent: Intent.SUCCESS}, key)
        // e.g. only the source files of the artifacts could be restored
        if (response?.data?.warning) toaster.show({message: response.data.warning, intent: Intent.WARNING, timeout: 15000})
      })
      // 409: the artifacts are missing, maybe being recreated by the CI
      .catch(error => toaster.show({message: errorMessage(error), intent: isArtifactsError(error) ? Intent.WARNING : Intent.DANGER, timeout: 15000}, key))
      .finally(() => {
        setWaiting(false)
        refresh()
      });
  }
  const local = ran_local_changes(output)
  const redo = () => act(
    () => http.post(`/api/v1/output/redo/${ref}/`, {is_pending: false, is_running: false}).then(response => {
      track('batch_start', { kind: 'redo', commit_id: commit?.id, n_runs: 1 }, { project_id: project })
      return response
    }),
    `Starting ${name} again…`,
    `Redoing ${name}`,
  )
  return (
    <ScrollingMenu>
      {children && <>{children}<MenuDivider title="Actions"/></>}
      {!is_logged && <LoginMenuItem text="Sign in to redo or delete"/>}
      {id && is_pending && <MenuItem
        icon="stop"
        text="Mark as failed"
        htmlTitle="For runs stuck as pending or running: their job is gone and will never report"
        intent={Intent.WARNING}
        minimal
        disabled={waiting || !is_logged}
        onClick={() => act(
          () => http.put(`/api/v1/output/${ref}/`, {is_pending: false, is_running: false, is_failed: true}),
          `Marking ${name} as failed…`,
          `Marked ${name} as failed`,
        )}
      />}
      {id && !is_pending && is_logged && <BatchesUnavailableMenuItem situation={redo_situation} project={project}/>}
      {id && !is_pending && <MenuItem
        icon="redo"
        text="Redo"
        intent={Intent.WARNING}
        minimal
        disabled={waiting || !is_logged || redo_situation.blocked}
        // a run that ran local changes would run its commit without them: say it first
        shouldDismissPopover={!local}
        onClick={() => local ? setConfirming('redo') : redo()}
      />}
      {id && !deleted && <MenuItem
        icon="trash"
        text="Delete…"
        htmlTitle="Delete the run, its metrics and its files"
        intent={Intent.DANGER}
        minimal
        disabled={waiting || !is_logged}
        shouldDismissPopover={!!onDelete}
        onClick={() => onDelete ? onDelete(output, { soft: false }) : setConfirming('delete')}
      />}
      {id && !deleted && <MenuItem
        icon="trash"
        text="Delete output files…"
        htmlTitle="Delete the run's files, keep its metrics"
        intent={Intent.DANGER}
        minimal
        disabled={waiting || !is_logged}
        shouldDismissPopover={!!onDelete}
        onClick={() => onDelete ? onDelete(output, { soft: true }) : setConfirming('delete-files')}
      />}
      {/* rendered in a portal; while it's open, the menu's popover stays open */}
      <Alert
        className={Classes.POPOVER_DISMISS}
        isOpen={confirming !== null}
        icon={confirming === 'redo' ? "redo" : "trash"}
        intent={confirming === 'redo' ? Intent.WARNING : Intent.DANGER}
        cancelButtonText="Cancel"
        confirmButtonText={confirming === 'redo' ? "Redo without them" : confirming === 'delete-files' ? "Delete files" : "Delete run"}
        canEscapeKeyCancel
        onCancel={() => setConfirming(null)}
        onConfirm={() => {
          if (confirming === 'redo') {
            setConfirming(null)
            return redo()
          }
          const files_only = confirming === 'delete-files'
          setConfirming(null)
          act(
            () => http.delete(`/api/v1/output/${ref}/`, files_only ? {params: {soft: true}} : undefined),
            `Deleting ${files_only ? 'the files of ' : ''}${name}…`,
            `Deleted ${files_only ? 'the files of ' : ''}${name}`,
          )
        }}
      >
        {confirming === 'redo'
          ? <><p><strong>Redo {name} without its local changes?</strong></p><p>{redo_local_note([output])}</p><p>To run it with them, get its code with <code>qa restore {run_ref(output) ?? '<run id>'}</code> and run it from there.</p></>
          : confirming === 'delete-files'
          ? <><p><strong>Delete the files of {name}?</strong></p><p>Its metrics are kept.</p></>
          : <><p><strong>Delete {name}?</strong></p><p>Its output files and metrics will be deleted. This can't be undone.</p></>}
        {confirming !== 'redo' && others && <p>It was run by <strong>{ran_by}</strong>.</p>}
      </Alert>
    </ScrollingMenu>
  )
}


// Asks WebCDE, running on the user's machine, to open the output.
// WebCDE is a desktop app that replays runs whose outputs have a cde.sh, its service listens on localhost:2020.
const open_in_webcde = async ({ output, commit, cde_sh }) => {
  const { platform } = output
  const cde_dir = cde_sh.replace(/\/?cde.sh$/, '')
  const { data: text } = await http.get(run_file_url(output, cde_sh), { responseType: 'text' })
  const command = text.replace(/"/g, '').trim();
  const name = output.test_input_path.split(".")[0]
  const wd = `${directoryPath(run_file_url(output, cde_dir) ?? output.output_dir_url, { windows: true })}\\`
  try {
    await http.post(`http://localhost:2020/CDE/Launch?WebCDE`, {
      os: platform,
      command, wd, name,
      commit: commit.id.slice(0, 8),
    })
  } catch (error) {
    // fetch fails without a response when nothing listens
    if (!error.response && !isAbort(error))
      error.webcde_unreachable = true
    throw error
  }
}

// A menu's button, with its tooltip in the menu's target. Not around the menu: React would see the pointer enter the tooltip's
// target when it's over the menu, and never leave it once the menu closes. The tooltip stayed, over the run pane's buttons.
// Nor when the menu gives the focus back to its button.
const MenuButton = ({ tooltip, ...props }) => tooltip
  ? <Tooltip content={tooltip} hoverOpenDelay={300} placement="top" openOnTargetFocus={false}><Button {...props}/></Tooltip>
  : <Button {...props}/>;

// The run's menu: what we know about it (what hovering its name shows, see RunName), then what users can do with it.
// The same in the run cards, the logs and the tables. Lists have 100s of runs: the menu is only created when opened.
// `pick_reference`: on run cards, users can pick the reference run it compares with
// `tooltip`: instead of the browser's
const RunMenuButton = ({ output, project, commit, type, style, pick_reference = false, tooltip }) => <LazyPopover placement="bottom-end" middleware={inside_window} content={
  <RunActionsMenu output={output} project={project} commit={commit}>
    {/* it changes what the run is compared with: first */}
    {pick_reference && <PickReferenceMenuItem output={output}/>}
    <RunInfoMenuItems project={project} commit={commit} output={output} type={type} />
  </RunActionsMenu>
}>
  <MenuButton tooltip={tooltip} title={tooltip ? undefined : `Run info, history and actions${annotates_input(output) ? ': annotate its input, redo, delete…' : ''}`} size="small" variant="minimal" icon="more" className={Classes.TEXT_MUTED} style={style} aria-label="Run actions"/>
</LazyPopover>

// The run's tags, after its name in a run card: its platform and configuration, attempt, local changes...
const OutputTags = ({ output, mismatch, output_ref, style }) => {
  const { platform, configurations, deleted } = output;
  return <span style={style}>
    {deleted && <Tag icon="trash">deleted</Tag>}
    <PlatformTag platform={platform} />
    {/* a pipeline's steps are shown as steps (PipelineSteps) */}
    <ConfigurationsTags configurations={without_steps(output, configurations)} tuning={output.extra_parameters} mismatch={mismatch} />
    <AttemptTag data={output.data} style={{ marginLeft: "5px" }}/>
    <FilesMissingTag output={output} style={{ marginLeft: "5px" }}/>
    <RegionNotReadTag output={output} style={{ marginLeft: "5px" }}/>
    <LocalChangesTag output={output} output_ref={output_ref}/>
    <MismatchTags mismatch={mismatch} configurations={configurations} tuning={output.extra_parameters} input={false} config={!started_from_code(output)}/>
    <AnnotationsChangedTag output={output} output_ref={output_ref} mismatch={mismatch}/>
  </span>
}

// What people do with a run card's run, grouped at the right of its header: open its output directory, copy its path
// (its link where people don't open the server's folders), (WebCDE), its simulation, then its menu: what we know about it and its
// actions. Each says what it does on hover.
// The menus open on click: their buttons only act directly when there is nothing to choose from.
const OutputActions = ({ output, output_ref, manifests, project, commit, type, style }) => {
  const [waiting, setWaiting] = useState(false)
  const refreshCommit = useRefreshCommit()
  // where users install WebCDE, from QABOARD_WEBCDE_INSTALLER
  const { webcde_installer } = useSiteConfig()
  const refresh = () => refreshCommit(project, commit.id)
  const { output_dir_url, deleted, output_type } = output;
  // where people don't open the server's folders, there is no path to copy, and WebCDE can't open the run
  const shared_paths = useSharedPaths()
  const cde_shs = !deleted && shared_paths ? Object.keys(manifests?.new ?? []).filter(path => path.endsWith("cde.sh")) : []
  const open_folder = output_ref ? "Open the output directory in the browser: this run's or the reference's" : "Open the output directory in the browser"
  const copy_folder = `Copy the ${shared_paths ? 'path of' : 'link to'} the output directory${output_ref ? ": this run's or the reference's" : ''}`
  return <span className="output-actions" style={style}>
    {cde_shs.map(cde_sh => {
      const cde_dir = cde_sh.replace(/\/?cde.sh$/, '')
      return <Tooltip key={cde_sh} content="Open in WebCDE">
      <Button
          outlined={true}
          size="small"
          style={{marginRight: "5px"}}
          disabled={waiting}
          icon="open-application"
          text={cde_shs.length === 1 ? 'WebCDE' : cde_dir}
          onClick={() => {
            setWaiting(true)
            open_in_webcde({ output, commit, cde_sh })
              .then(() => toaster.show({message: "Sent to WebCDE", intent: Intent.SUCCESS}))
              .catch(error => {
                const help_text = `Could not connect to WebCDE (CDEWebService) on your computer. Please start WebCDE.exe${webcde_installer ? ` (install it from ${webcde_installer})` : ''}.`
                toaster.show({
                  message: error.webcde_unreachable ? help_text : errorMessage(error),
                  intent: Intent.DANGER,
                });
              })
              .finally(() => {
                setWaiting(false)
                refresh()
              });
          }}
      />
      </Tooltip>}
    )}
    {/* after WebCDE, which only shows once the files are known: the button doesn't move under the pointer */}
    {output_type !== 'optim_iteration' && !output.is_pending && !deleted && !started_from_code(output) && <Tooltip content="Open its blocks, parameters and images here, and run it again with other values" hoverOpenDelay={300} placement="top">
      <Button outlined={true} size="small" style={{marginRight: "5px"}} icon="wrench" text="Simulation" onClick={() => open_simulation(output)}/>
    </Tooltip>}

    {output_ref ? <PopoverNext placement="bottom" content={
      <Menu>
        <MenuItem
          text="Open the output directory in the browser"
          target="_blank"
          rel="noopener noreferrer"
          href={folder_url(output_dir_url)}
          className={Classes.TEXT_MUTED} minimal
          icon="folder-shared-open"
        />
        <MenuItem
          text="Open the reference's output directory in the browser"
          target="_blank"
          rel="noopener noreferrer"
          href={folder_url(output_ref.output_dir_url)}
          className={Classes.TEXT_MUTED} minimal
          icon="folder-shared-open"
        />
      </Menu>}
    >
      <Tooltip content={open_folder} hoverOpenDelay={300} placement="top">
        <Button size="small" variant="minimal" icon="folder-shared-open" className={Classes.TEXT_MUTED} aria-label="Open the output directory"/>
      </Tooltip>
    </PopoverNext> : <Tooltip content={open_folder} hoverOpenDelay={300} placement="top">
      <AnchorButton
        size="small"
        variant="minimal"
        icon="folder-shared-open"
        className={Classes.TEXT_MUTED}
        aria-label="Open the output directory"
        target="_blank"
        rel="noopener noreferrer"
        href={folder_url(output_dir_url)}
      />
    </Tooltip>}

    {/* this run's or the reference's, else one button, unless there are Windows paths to choose from */}
    {(output_ref || (shared_paths && hasPathMappings())) ? <PopoverNext placement="bottom" content={
      <Menu>
        {output_ref && <MenuDivider title="New run" />}
        <CopyFolderMenuItems url={output_dir_url} what="the output directory" text="Copy output directory" className={Classes.TEXT_MUTED} minimal/>
        {output_ref && <>
          <MenuDivider title="Reference run" />
          <CopyFolderMenuItems url={output_ref.output_dir_url} what="the reference's output directory" text="Copy the reference's output directory" className={Classes.TEXT_MUTED} minimal/>
        </>}
      </Menu>}
    >
      <Tooltip content={copy_folder} hoverOpenDelay={300} placement="top" openOnTargetFocus={false}>
        <Button size="small" variant="minimal" icon={shared_paths ? 'duplicate' : 'link'} className={Classes.TEXT_MUTED} aria-label={shared_paths ? 'Copy the output directory' : 'Copy the link to the output directory'}/>
      </Tooltip>
    </PopoverNext> : <CopyFolderButton url={output_dir_url} what="the output directory" size="small" variant="minimal" className={Classes.TEXT_MUTED} placement="top"/>}

    {output_type !== "batch" && <RunMenuButton output={output} project={project} commit={commit} type={type} pick_reference
      tooltip={`Run info and actions: ${annotates_input(output) ? 'annotate its input' : 'its input'}, its Trends, who sent it, redo, delete…`}/>}
  </span>
}


export { hidden_keys, RunActionsMenu, RunMenuButton, PlatformTag, ConfigurationsTags, MismatchTags, AnnotationsChangedTag, OutputActions, OutputTags, RunBadge, badge_text, RunBadges, runName, style_skeleton };
