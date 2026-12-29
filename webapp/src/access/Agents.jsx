// A project's agents (`qa agent run` on its team's machines) and the CI workflow that runs batches when none of them
// is running, on the project's Access page, for its owners: which agents exist and whether they run, what they
// were asked lately, and the workflow QA-Board starts. Agents are service accounts' tokens with the Agent scope:
// they are created in the section above. Docs: /docs/backend-admin/agents
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, Button, Classes, Dialog, DialogBody, DialogFooter, FormGroup, HTMLSelect, HTMLTable, InputGroup, Intent, Radio, RadioGroup, Tag,
} from "@blueprintjs/core";

import { http, errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { useSiteConfig, useExportDestinations } from "../hooks/server";
import { wait_units, waitParts, waitText } from "../batches/agents";
import { projectSettingsQuery, saveAgentsWait } from "../projectAdmin/api";
import { Time } from "../settings/format";
import { Loading, QueryError } from "../components/states";
import { Callout, Heading } from "../components/headings";


// {enabled, exclusive, agents: [{name, account, online, seen_at, version, refs, repositories, busy, batches, export_roots}], requests, dispatch}
const agentsQuery = project => ({
  queryKey: ['agents', project],
  queryFn: async ({ signal }) => (await http.get('/api/v1/agents', { params: { project }, signal })).data,
  staleTime: 15 * 1000,
  refetchInterval: 30 * 1000,
});

// The workflow set for exactly this project (a folder's is shown by `agents.dispatch`): {dispatch} or {dispatch: null}
const dispatchQuery = project => ({
  queryKey: ['agents', project, 'dispatch'],
  queryFn: async ({ signal }) => (await http.get('/api/v1/agents/dispatch', { params: { project }, signal })).data?.dispatch ?? null,
  staleTime: 30 * 1000,
});

const request_intents = { done: Intent.SUCCESS, failed: Intent.DANGER, expired: Intent.WARNING, stopped: Intent.NONE, running: Intent.PRIMARY, claimed: Intent.PRIMARY, waiting: Intent.NONE };

const list = values => Array.isArray(values) && values.length > 0 ? values.join(', ') : null;


const WorkflowDialog = ({ project, current, isOpen, onClose }) => {
  const queryClient = useQueryClient();
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const values = form ?? { provider: current?.provider ?? 'github', repo: current?.repo ?? '', workflow: current?.workflow || 'qaboard-agent.yml', ref: current?.ref ?? '', token: '' };
  const gitlab = values.provider === 'gitlab';
  const set = name => event => setForm({ ...values, [name]: event.currentTarget.value });
  const close = () => {
    setForm(null);
    setError(null);
    onClose();
  };
  const save = () => {
    setBusy(true);
    setError(null);
    const body = {
      ...(gitlab ? { provider: 'gitlab' } : { workflow: values.workflow.trim() }),
      repo: values.repo.trim(), ...(values.ref.trim() ? { ref: values.ref.trim() } : {}), ...(values.token.trim() ? { token: values.token.trim() } : {}),
    };
    http.put('/api/v1/agents/dispatch', body, { params: { project } })
      .then(() => queryClient.invalidateQueries({ queryKey: ['agents', project] }))
      .then(() => {
        toaster.show({ message: `QA-Board starts ${gitlab ? 'a pipeline' : body.workflow} of ${body.repo} when a batch waits`, intent: Intent.SUCCESS, icon: 'tick', timeout: 4000 });
        close();
      })
      // GitHub's answer says what to fix: it stays in the dialog
      .catch(e => setError(errorMessage(e)))
      .finally(() => setBusy(false));
  };
  const keeps_token = !!current && current.token === 'project' && values.repo.trim() === current.repo && values.provider === (current.provider ?? 'github');
  return <Dialog isOpen={isOpen} onClose={close} title="Run batches in your CI" icon="git-branch" style={{ width: 560 }}>
    <DialogBody>
      <p className={Classes.TEXT_MUTED}>
        When a batch waits and no agent of the project is running, QA-Board starts a job of your CI. It
        runs <code>qa agent run --once</code> with an agent's token, takes the batch and ends.
      </p>
      <RadioGroup inline label="Your CI" selectedValue={values.provider} onChange={set('provider')}>
        <Radio value="github" label="GitHub Actions"/>
        <Radio value="gitlab" label="GitLab CI"/>
      </RadioGroup>
      <FormGroup label={gitlab ? "Project" : "Repository"} labelFor="agents-workflow-repo" helperText={gitlab ? "Its path on GitLab, like acme/camera/app." : "On GitHub, like acme/app."}>
        <InputGroup id="agents-workflow-repo" value={values.repo} onChange={set('repo')} placeholder={gitlab ? "acme/camera/app" : "acme/app"} autoFocus/>
      </FormGroup>
      {!gitlab && <FormGroup label="Workflow file" labelFor="agents-workflow-file" helperText="In .github/workflows/, with an `on: workflow_dispatch` trigger.">
        <InputGroup id="agents-workflow-file" value={values.workflow} onChange={set('workflow')} placeholder="qaboard-agent.yml"/>
      </FormGroup>}
      <FormGroup
        label="Branch"
        labelFor="agents-workflow-ref"
        labelInfo={gitlab ? undefined : "(optional)"}
        helperText={gitlab
          ? "The branch the pipeline runs on. Its .gitlab-ci.yml has a job that runs for pipelines with the variable QABOARD_AGENT."
          : "The branch whose workflow file is used. Default: the repository's default branch."}
      >
        <InputGroup id="agents-workflow-ref" value={values.ref} onChange={set('ref')} placeholder="main"/>
      </FormGroup>
      <FormGroup
        label={gitlab ? "Pipeline trigger token" : "GitHub token"}
        labelFor="agents-workflow-token"
        labelInfo={keeps_token ? "(leave empty to keep the saved one)" : undefined}
        helperText={gitlab
          ? "From the project's Settings > CI/CD > Pipeline trigger tokens: it starts pipelines and does nothing else. Kept encrypted, never shown again, only sent to GitLab. It is checked when the first batch starts."
          : "A fine-grained token for this repository alone, with the Actions permission (read and write). Kept encrypted, never shown again, only sent to GitHub."}
      >
        <InputGroup id="agents-workflow-token" type="password" autoComplete="off" value={values.token} onChange={set('token')} placeholder={gitlab ? "glptt-..." : "github_pat_..."}/>
      </FormGroup>
      {error && <Callout intent={Intent.DANGER} role="alert">{error}</Callout>}
    </DialogBody>
    <DialogFooter actions={<>
      <Button text="Cancel" onClick={close}/>
      <Button intent={Intent.PRIMARY} text={gitlab ? "Save" : "Check with GitHub and save"} loading={busy} disabled={!values.repo.trim() || (gitlab ? !values.ref.trim() : !values.workflow.trim())} onClick={save}/>
    </>}/>
  </Dialog>;
};


const Workflow = ({ project, inherited }) => {
  const queryClient = useQueryClient();
  const { data: own, isPending, error, refetch } = useQuery(dispatchQuery(project));
  const [editing, setEditing] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [busy, setBusy] = useState(false);
  const remove = () => {
    setBusy(true);
    http.delete('/api/v1/agents/dispatch', { params: { project } })
      .then(() => queryClient.invalidateQueries({ queryKey: ['agents', project] }))
      .catch(e => toaster.show({ message: errorMessage(e), intent: Intent.DANGER, timeout: 8000 }))
      .finally(() => {
        setBusy(false);
        setRemoving(false);
      });
  };
  // a folder's workflow serves this project too: said, and a workflow of its own replaces it
  const from_folder = !own && inherited && inherited.project !== project ? inherited : null;
  return <div style={{ marginTop: 16 }}>
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: '8px 12px', marginBottom: 4 }}>
      <Heading look={5} level={3} style={{ margin: 0 }}>Run batches in your CI</Heading>
      {!isPending && !error && <span>
        <Button size="small" icon={own ? 'edit' : 'plus'} text={own ? 'Change' : 'Set a workflow'} onClick={() => setEditing(true)}/>
        {own && <>{' '}<Button size="small" variant="minimal" icon="trash" intent={Intent.DANGER} aria-label="Remove the workflow" onClick={() => setRemoving(true)}/></>}
      </span>}
    </div>
    {isPending && <Loading label="Loading the workflow"/>}
    {error && <QueryError error={error} refetch={refetch} what="the workflow"/>}
    {!isPending && !error && (own
      ? <>
        <p style={{ margin: '4px 0' }}>
          When a batch waits and no agent is running, QA-Board starts <strong>{own.provider === 'gitlab' ? 'a GitLab pipeline' : own.workflow}</strong> of <strong>{own.repo}</strong> on <code>{own.ref}</code>,
          with {own.provider === 'gitlab' ? "the project's trigger token" : own.token === 'project' ? "the project's GitHub token" : "the server's GitHub token"}.
        </p>
        {own.usable === false && <Callout intent={Intent.WARNING} compact>{own.problem || "QA-Board can't start it."}</Callout>}
        {own.dispatched_at && <p className={Classes.TEXT_MUTED} style={{ margin: '4px 0' }}>
          Last started <Time iso={own.dispatched_at}/>{own.last_status && own.last_status !== 'started' ? <>: {own.last_status}</> : null}
        </p>}
      </>
      : <p className={Classes.TEXT_MUTED} style={{ margin: '4px 0', maxWidth: 720 }}>
        {from_folder
          ? <>The CI job of <strong>{from_folder.project}</strong> runs this project's batches too: {from_folder.label ?? `${from_folder.workflow} of ${from_folder.repo}`}. Set one here to use another.</>
          : <>No machine to keep running: a job of your repository's CI (GitHub Actions, GitLab CI) can be the agent. QA-Board starts it when a batch waits and no agent is running.</>}
      </p>)}
    <WorkflowDialog key={editing ? 'open' : 'closed'} project={project} current={own} isOpen={editing} onClose={() => setEditing(false)}/>
    <Alert
      isOpen={removing}
      icon="trash"
      intent={Intent.DANGER}
      cancelButtonText="Cancel"
      confirmButtonText="Remove"
      loading={busy}
      onCancel={() => setRemoving(false)}
      onConfirm={remove}
      canEscapeKeyCancel
    >
      <p>Stop starting <strong>{own?.provider === 'gitlab' ? 'pipelines' : own?.workflow}</strong> of <strong>{own?.repo}</strong>? Its saved token is deleted. Batches then wait for an agent that runs.</p>
    </Alert>
  </div>;
};


const WaitDialog = ({ project, wait, isOpen, onClose }) => {
  const queryClient = useQueryClient();
  const own = wait.wait_minutes;
  const parts = waitParts(own || wait.server_wait_minutes || 15);
  const [choice, setChoice] = useState(own === null ? 'server' : own === 0 ? 'forever' : 'own');
  const [count, setCount] = useState(String(parts.count));
  const [unit, setUnit] = useState(parts.unit);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const valid = choice !== 'own' || (/^\d+$/.test(count.trim()) && Number(count) > 0);
  const save = () => {
    setBusy(true);
    setError(null);
    const minutes = choice === 'server' ? null : choice === 'forever' ? 0 : Number(count) * Object.fromEntries(wait_units)[unit];
    saveAgentsWait(queryClient, project, minutes)
      .then(() => queryClient.invalidateQueries({ queryKey: ['agents', project] }))
      .then(onClose)
      .catch(e => setError(errorMessage(e)))
      .finally(() => setBusy(false));
  };
  return <Dialog isOpen={isOpen} onClose={onClose} title="How long batches wait for an agent" icon="time" style={{ width: 480 }}>
    <DialogBody>
      <RadioGroup label="When none of the project's agents is running, a batch waits" selectedValue={choice} onChange={event => setChoice(event.currentTarget.value)}>
        <Radio value="server" label={wait.server_wait_minutes === 0 ? "As the server says: until an agent comes" : `As long as the server says: ${waitText(wait.server_wait_minutes)}`}/>
        <Radio value="own" label="This long:"/>
        <div style={{ display: 'flex', gap: 8, margin: '0 0 10px 26px' }}>
          <InputGroup
            type="number" min={1} step={1} aria-label="How long" value={count} style={{ width: 100 }}
            onChange={event => {
              setChoice('own');
              setCount(event.currentTarget.value);
            }}
          />
          <HTMLSelect
            aria-label="Unit" value={unit} options={wait_units.map(([name]) => name)}
            onChange={event => {
              setChoice('own');
              setUnit(event.currentTarget.value);
            }}
          />
        </div>
        <Radio value="forever" label="Until an agent comes, even days later"/>
      </RadioGroup>
      <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>It also applies to the batches that wait now.</p>
      {error && <Callout intent={Intent.DANGER} role="alert" style={{ marginTop: 12 }}>{error}</Callout>}
    </DialogBody>
    <DialogFooter actions={<>
      <Button text="Cancel" onClick={onClose}/>
      <Button intent={Intent.PRIMARY} text="Save" loading={busy} disabled={!valid} onClick={save}/>
    </>}/>
  </Dialog>;
};


// How long a batch waits when no agent can take it: the project's own setting, else the server's
const Wait = ({ project }) => {
  const { email_notifications } = useSiteConfig();
  const { data: settings } = useQuery(projectSettingsQuery(project));
  const [editing, setEditing] = useState(false);
  const wait = settings?.agents;
  if (!wait) return null;
  const minutes = wait.wait_minutes ?? wait.server_wait_minutes;
  return <div style={{ marginTop: 16 }}>
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: '8px 12px', marginBottom: 4 }}>
      <Heading look={5} level={3} style={{ margin: 0 }}>How long batches wait</Heading>
      {settings.can_manage && <Button size="small" icon="edit" text="Change" aria-label="Change how long batches wait" onClick={() => setEditing(true)}/>}
    </div>
    <p style={{ margin: '4px 0', maxWidth: 720 }} data-testid="agents-wait">
      {minutes === 0
        ? <>When no agent is running, a batch waits <strong>until one comes</strong>, even days later</>
        : <>When no agent is running, a batch waits <strong>{waitText(minutes)}</strong>, then it expires{email_notifications && ' and who started it gets an email'}</>}
      {wait.wait_minutes === null ? " (the server's setting). " : '. '}
      <span className={Classes.TEXT_MUTED}>Behind a busy agent, batches wait as long as needed.</span>
    </p>
    {editing && <WaitDialog project={project} wait={wait} isOpen onClose={() => setEditing(false)}/>}
  </div>;
};


export const Agents = ({ project }) => {
  const { docs_root } = useSiteConfig();
  const { data, isPending, error, refetch } = useQuery(agentsQuery(project));
  // exports to team machines: only when the server's admins turn them on (storage.export_destinations)
  const agents_offered = useExportDestinations().includes('agent');
  const agents = data?.agents ?? [];
  const requests = (data?.requests ?? []).slice(0, 8);
  const docs = docs_root ? <a href={`${docs_root}docs/backend-admin/agents`} target="_blank" rel="noopener noreferrer">How agents work</a> : null;
  return <section aria-label="Agents" style={{ marginTop: 24 }}>
    <Heading look={4} style={{ margin: '0 0 8px' }}>Agents</Heading>
    <p className={Classes.TEXT_MUTED} style={{ margin: '0 0 4px', maxWidth: 720 }}>
      An agent runs the batches people start from QA-Board on a machine of yours: <code>qa agent run</code> there asks
      for them. To add one, create a token with the <strong>Agent</strong> scope for a service account above. {docs}
    </p>
    <p className={Classes.TEXT_MUTED} style={{ margin: '0 0 12px', maxWidth: 720 }}>
      {data?.exclusive === false
        ? <>This server runs batches itself: an agent runs those sent to it (<strong>Run on</strong> in Run tests / tuning). </>
        : null}
      With <code>--export-to NAME=FOLDER</code>, it also writes the exports people send to it: the export
      dialog offers its folders as <strong>A team machine</strong>{agents_offered ? '' : <>, once the server's administrators
      add <code>agent</code> to <strong>Export destinations</strong> (Admin → Settings → Storage)</>}.
    </p>
    {isPending && <Loading label="Loading the agents"/>}
    {error && <QueryError error={error} refetch={refetch} what="the agents"/>}
    {!isPending && !error && <>
      {agents.length === 0
        ? <p className={Classes.TEXT_MUTED}>No agent yet.</p>
        : <div style={{ overflowX: 'auto' }}>
          <HTMLTable compact style={{ width: '100%', minWidth: 640 }} aria-label="Agents">
            <thead>
              <tr><th>Agent</th><th>State</th><th>Last asked for work</th><th>Does</th><th>Version</th></tr>
            </thead>
            <tbody>
              {agents.map(agent => <tr key={agent.id} data-testid={`agent-${agent.name}`}>
                <td>
                  <strong style={{ overflowWrap: 'anywhere' }}>{agent.name}</strong>
                  <div className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>{agent.account}</div>
                </td>
                <td>
                  {agent.expired
                    ? <Tag minimal intent={Intent.DANGER}>Token expired</Tag>
                    : agent.online
                      ? <Tag minimal intent={Intent.SUCCESS}>{agent.busy ? 'Running, busy' : 'Running'}</Tag>
                      : <Tag minimal>{agent.seen_at ? 'Not running' : 'Never started'}</Tag>}
                  {agent.expired
                    ? <div className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>Create a new token for {agent.account}, and restart the agent with it.</div>
                    : agent.expires_at && <div className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>Its token expires <Time iso={agent.expires_at}/></div>}
                </td>
                <td><Time iso={agent.seen_at} never="Never"/></td>
                <td style={{ fontSize: 12 }}>
                  {list(agent.repositories)
                    ? <>Batches of {list(agent.repositories)}</>
                    : <span className={Classes.TEXT_MUTED}>{agent.batches === false ? 'No batches' : 'Batches: not said yet'}</span>}
                  {list(agent.refs) && <div className={Classes.TEXT_MUTED}>{agent.refs.includes('*') ? 'any branch' : `branches: ${list(agent.refs)}`}</div>}
                  {list(agent.export_roots) && <div>Exports into {list(agent.export_roots)}</div>}
                </td>
                <td>{agent.version ?? <span className={Classes.TEXT_MUTED}>-</span>}</td>
              </tr>)}
            </tbody>
          </HTMLTable>
        </div>}
      {requests.length > 0 && <div style={{ marginTop: 16 }}>
        <Heading look={5} level={3} style={{ margin: '0 0 4px' }}>Latest batches asked of them</Heading>
        <div style={{ overflowX: 'auto' }}>
          <HTMLTable compact style={{ width: '100%', minWidth: 640 }} aria-label="Latest batches asked of agents">
            <tbody>
              {requests.map(request => <tr key={request.id}>
                <td><Tag minimal intent={request_intents[request.status] ?? Intent.NONE}>{request.status}</Tag></td>
                <td><strong style={{ overflowWrap: 'anywhere' }}>{request.batch_label}</strong> <code className={Classes.TEXT_MUTED}>{String(request.commit ?? '').slice(0, 8)}</code></td>
                <td>{request.agent ?? <span className={Classes.TEXT_MUTED}>no agent yet</span>}</td>
                <td><Time iso={request.created_at}/></td>
                <td style={{ fontSize: 12, overflowWrap: 'anywhere', maxWidth: 360 }}>{request.message}</td>
              </tr>)}
            </tbody>
          </HTMLTable>
        </div>
      </div>}
      <Wait project={project}/>
      <Workflow project={project} inherited={data?.dispatch}/>
    </>}
  </section>;
};

export default Agents;
