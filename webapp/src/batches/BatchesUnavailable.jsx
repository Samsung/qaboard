// What people read where batches can't start (or runs can't be redone) from the web app: why, what they can do now,
// and how a server is set up to run them, with the docs. The situation comes from batches/batchSituation.js; every button
// that starts a batch or redoes runs shows this, before people click, instead of a refusal after.
import { useState } from "react";
import { Button, Classes, Dialog, DialogBody, DialogFooter, Intent, MenuItem } from "@blueprintjs/core";

import { useSiteConfig, useUser } from "../hooks/server";
import { history } from "../routing/router";
import { path_segment } from "../routing/selection";
import { blocked_summary, remedies, useAgentCommand } from "./batchSituation";
import { CodeBlock } from "../components/CodeBlock";
import { Callout } from "../components/headings";
import { Details } from "../components/states";


// A link to a page of the web app, without reloading it
const AppLink = ({ to, children }) => <a href={to} onClick={event => {
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  history.push(to);
}}>{children}</a>;

const DocsLink = ({ path, children }) => {
  const { docs_root } = useSiteConfig();
  return <a href={`${docs_root}${path}`} target="_blank" rel="noopener noreferrer">{children}</a>;
};


// The steps, for everyone: what applies to them is said, the rest is linked
const WhatYouCanDo = ({ situation, project }) => {
  const command = useAgentCommand(project);
  const user = useUser();
  const { reason, redo } = situation;
  const access = <AppLink to={`/${path_segment(project)}/access`}>Access page</AppLink>;
  const items = remedies(situation).map(remedy => {
    if (remedy === 'agent') {
      if (reason === 'agents_expired')
        return <li key={remedy}>The project's owners create a new token for the agent's service account, on the project's {access}, and restart the agent with it.</li>;
      if (reason === 'agents_offline' || reason === 'agent_offline')
        return <li key={remedy}>
          Start the agent where it runs (<code>qa agent run</code>, as its team set it up). Once it asks for work,
          the button works, within a minute.
          {reason === 'agents_offline' && <> Or the project's owners set a CI workflow on its {access}: QA-Board then
            starts a CI job when no agent runs. <DocsLink path="docs/backend-admin/agents#ci">Batches in your CI</DocsLink></>}
        </li>;
      return <li key={remedy}>
        <strong>Run an agent</strong> on a machine that can run the project's batches: it asks QA-Board for them and
        runs them there. Its token is a service account's with the <strong>Agent</strong> scope: the project's owners
        create it on its {access}. Then:
        <CodeBlock code={command} language="shell" style={{ margin: '6px 0' }} data-testid="agent-command"/>
        No machine to keep running? Your CI can be the agent. <DocsLink path="docs/backend-admin/agents">How to set up an agent</DocsLink>
      </li>;
    }
    if (remedy === 'other_agent')
      return <li key={remedy}>Choose another agent in <strong>Run on</strong>.</li>;
    if (remedy === 'terminal')
      return <li key={remedy}>
        {redo ? <>Run the batch again with <code>qa batch</code></> : <>Run the batch with <code>qa batch</code></>} from
        your CI or a terminal, in a checkout of the commit: it works as usual. <DocsLink path="docs/batches-running-on-multiple-inputs">Batches</DocsLink>
      </li>;
    // admins aren't told to ask themselves: they get their setting
    if (remedy === 'admins' && user.is_admin)
      return <li key={remedy}>
        {reason === 'no_lsf_bridge' ? 'Set up the LSF bridge, or choose' : 'Choose'} where the server runs batches:{' '}
        <AppLink to="/admin/settings?q=QABOARD_TUNING_RUNNER">QABOARD_TUNING_RUNNER in Admin → Settings</AppLink>.
      </li>;
    if (remedy === 'admins')
      return <li key={remedy}>
        {reason === 'no_lsf_bridge'
          ? <>Ask the server's administrators to set up its LSF bridge.</>
          : reason === 'unknown_runner'
            ? <>Ask the server's administrators to fix where it runs batches.</>
            : <>Ask the server's administrators to choose where it runs batches.</>}
      </li>;
    return null;
  });
  return <ul className={Classes.LIST} style={{ margin: '4px 0 8px' }}>{items}</ul>;
};

// How a server runs batches, for everyone, folded (admins get their setting in what they can do)
const HowServersRunBatches = ({ situation }) => {
  return <div className={Classes.TEXT_MUTED} data-testid="batches-setup">
    <Details summary="How servers run batches">
      Its administrators choose a runner (Kubernetes, LSF, Celery workers or the server's own container), or each team
      runs agents on its own machines, or in its CI. <DocsLink path={`docs/backend-admin/runners${situation.reason === 'no_lsf_bridge' ? '#lsf' : ''}`}>Runners</DocsLink>
      {' · '}<DocsLink path="docs/backend-admin/agents">Agents</DocsLink>
    </Details>
  </div>;
};

const title_of = situation => situation.redo ? "Runs can't be redone from here" : "Batches can't start from here";

/**
 * Why nothing can run the batch from here, what to do, how servers are set up: a callout, where there is room.
 * With a situation that isn't blocked, it says nothing, except when the agents may refuse the commit's branch.
 * `note`: what else the page needs, said after what to do, so that the page shows one blocking reason, not two.
 */
export const BatchesUnavailable = ({ situation, project, style, compact = false, note }) => {
  if (situation?.branch_note) return <BranchNote situation={situation} style={style}/>;
  if (!situation?.blocked) return null;
  return <Callout intent={Intent.WARNING} icon="info-sign" title={title_of(situation)} style={style} compact={compact} data-testid="batches-unavailable">
    <p style={{ margin: '0 0 6px' }}>{blocked_summary(situation)}</p>
    <div>You can:</div>
    <WhatYouCanDo situation={situation} project={project}/>
    {note && <p style={{ margin: '0 0 8px' }} data-testid="batches-unavailable-note">{note}</p>}
    <HowServersRunBatches situation={situation}/>
  </Callout>;
};

// The project's agents run other branches: they may refuse this commit
const BranchNote = ({ situation, style }) => {
  const { branch, refs } = situation.branch_note;
  return <Callout intent={Intent.WARNING} icon="git-branch" compact style={style} data-testid="batches-branch-note">
    The project's agents run commits of {refs.includes('*') ? 'any branch' : refs.map((ref, idx) => <span key={ref}>{idx > 0 && ', '}<code>{ref}</code></span>)} only.
    This commit is on <code>{branch}</code>: unless it is also on one of those, the agent refuses it. Merge it first, or ask who runs the agent
    to add the branch (<code>--refs</code>). <DocsLink path="docs/backend-admin/agents#security">Why</DocsLink>
  </Callout>;
};

export const BatchesUnavailableDialog = ({ situation, project, isOpen, onClose }) => <Dialog
  isOpen={isOpen}
  onClose={onClose}
  title={title_of(situation)}
  icon="info-sign"
  style={{ width: 640, maxWidth: 'calc(100vw - 32px)' }}
>
  <DialogBody>
    <p>{blocked_summary(situation)}</p>
    <div>You can:</div>
    <WhatYouCanDo situation={situation} project={project}/>
    <HowServersRunBatches situation={situation}/>
  </DialogBody>
  <DialogFooter actions={<Button onClick={onClose}>Close</Button>}/>
</Dialog>;

// Next to a disabled button: the reason, and a link to the rest
export const BatchesUnavailableHint = ({ situation, project, style }) => {
  const [open, setOpen] = useState(false);
  if (!situation?.blocked) return null;
  return <span className={Classes.TEXT_MUTED} style={{ fontSize: 12, ...style }} data-testid="batches-unavailable-hint">
    {blocked_summary(situation)}{' '}
    <Button variant="minimal" size="small" intent={Intent.PRIMARY} text="Why, and what to do" onClick={() => setOpen(true)}/>
    {open && <BatchesUnavailableDialog situation={situation} project={project} isOpen onClose={() => setOpen(false)}/>}
  </span>;
};

// In a menu whose redo items are disabled: the reason, and the rest in a dialog
export const BatchesUnavailableMenuItem = ({ situation, project }) => {
  const [open, setOpen] = useState(false);
  if (!situation?.blocked) return null;
  return <>
    <MenuItem
      icon="info-sign"
      text={<span style={{ whiteSpace: 'normal', display: 'block', maxWidth: 300 }}>{blocked_summary(situation)} <u>Why, and what to do</u></span>}
      shouldDismissPopover={false}
      onClick={() => setOpen(true)}
      data-testid="batches-unavailable-menu"
    />
    {/* in a portal: while it's open, the menu's popover stays open */}
    {open && <BatchesUnavailableDialog situation={situation} project={project} isOpen onClose={() => setOpen(false)}/>}
  </>;
};
