// /<project>/admin/secrets: keys the project's integrations send (a webhook's token, a Jenkins job's trigger token),
// kept on the server instead of in qaboard.yaml (backend/project_secrets.py, docs/rfcs/project-integrations-and-secrets.md).
// Developers see their names and hosts, to write the integrations; owners (and a folder's) add, change and remove them.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, Button, Classes, Dialog, DialogBody, DialogFooter, FormGroup, HTMLSelect, HTMLTable, InputGroup, Intent, Tag, TextArea, Tooltip,
} from "@blueprintjs/core";
import styled from "styled-components";

import { Link } from "../routing/router";
import { errorMessage } from "../api/http";
import { useSelected } from "../routing/selection";
import { useSiteConfig } from "../hooks/server";
import { usePageTitle, join_title, project_name } from "../routing/pageTitle";
import { Loading, QueryError, NonIdealState } from "../components/states";
import { Heading } from "../components/headings";
import { docsUrl } from "../admin/settings/SettingRow";
import { toaster } from "../toaster";
import { copyWithToast } from "../utils/clipboard";
import { Time } from "../settings/format";
import { ProjectAdminTabs, project_admin_pages } from "./ProjectAdminTabs";
import { project_audit_page } from "./api";
import { projectSecretsQuery, saveSecret, deleteSecret, scopes_of, parse_hosts, reference_of, SECRET_NAME } from "./secrets";


const DOCS = '/docs/triggering-third-party-tools#secrets';

const Page = styled.div`
  box-sizing: border-box;
  width: 100%;
  max-width: 1100px;
  min-width: 0;
  padding: 66px clamp(16px, 4%, 40px) 40px;

  section + section {
    margin-top: 28px;
  }
  .qa-good-to-know {
    margin: 0;
    padding-left: 18px;
    max-width: 760px;
    li {
      margin-bottom: 4px;
    }
  }
  td {
    vertical-align: top;
  }
`;

const mono = { className: Classes.MONOSPACE_TEXT, style: { overflowWrap: 'anywhere' } };

const NotForViewers = ({ project, error }) => <NonIdealState
  icon="lock"
  title="Developers and owners only"
  description={<>
    <p>The project's developers see which secrets its integrations can use, and its owners change them.</p>
    {errorMessage(error) && <p className={Classes.TEXT_MUTED}>{errorMessage(error)}</p>}
  </>}
  action={<Link to={project_admin_pages(project)[0].to}>See who has which role</Link>}
/>;

const empty_form = scope => ({ scope, name: '', value: '', hosts: '', note: '' });

// Adds a secret, or changes one (`secret`): its value is only sent when typed again
const SecretDialog = ({ project, secret, isOpen, onClose }) => {
  const queryClient = useQueryClient();
  const editing = !!secret;
  const [form, setForm] = useState(() => secret
    ? { scope: secret.scope, name: secret.name, value: '', hosts: secret.hosts.join(', '), note: secret.note ?? '' }
    : empty_form(project));
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);
  const update = changes => { setForm(previous => ({ ...previous, ...changes })); setError(null); };
  const hosts = parse_hosts(form.hosts);
  const name_ok = SECRET_NAME.test(form.name);
  const can_save = name_ok && hosts.length > 0 && (editing || form.value.length > 0) && !saving;
  const save = async () => {
    setSaving(true);
    try {
      await saveSecret(queryClient, project, form.scope, { name: form.name, value: form.value, hosts, note: form.note });
      toaster.show({ message: `${form.name} ${editing ? 'saved' : 'added'}`, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });
      onClose();
    } catch (e) {
      setError(errorMessage(e));
    } finally {
      setSaving(false);
    }
  };
  return <Dialog isOpen={isOpen} onClose={onClose} title={editing ? `Change ${secret.name}` : "Add a secret"} icon="key" style={{ width: 560 }}>
    <DialogBody>
      {!editing && scopes_of(project).length > 1 && <FormGroup label="For" labelFor="secret-scope"
        helperText="A folder's secrets are used by all its projects, unless they have one of the same name. Only the folder's owners set them.">
        <HTMLSelect id="secret-scope" value={form.scope} onChange={e => update({ scope: e.target.value })} fill
          options={scopes_of(project).map((scope, n) => ({ value: scope, label: n === 0 ? `${scope} (this project)` : `${scope}/ and its projects` }))}/>
      </FormGroup>}
      <FormGroup label="Name" labelFor="secret-name"
        helperText={editing ? null : form.name && !name_ok ? "Capitals, digits and underscores, starting with a letter." : <>Integrations use it as <code>{reference_of(form.name || 'NAME')}</code></>}
        intent={form.name && !name_ok ? Intent.DANGER : Intent.NONE}>
        <InputGroup id="secret-name" value={form.name} onChange={e => update({ name: e.target.value.toUpperCase().replace(/[^A-Z0-9_]/g, '_') })}
          disabled={editing} placeholder="JENKINS_TOKEN" className={Classes.MONOSPACE_TEXT} spellCheck={false} autoFocus={!editing} autoComplete="off"/>
      </FormGroup>
      <FormGroup label="Value" labelFor="secret-value" helperText={editing ? "Leave it empty to keep the current value. Stored encrypted, never shown again." : "Stored encrypted, and never shown again."}>
        <InputGroup id="secret-value" type="password" value={form.value} onChange={e => update({ value: e.target.value })}
          placeholder={editing ? "unchanged" : ""} autoComplete="new-password" spellCheck={false} autoFocus={editing}/>
      </FormGroup>
      <FormGroup label="Hosts it may be sent to" labelFor="secret-hosts"
        helperText={hosts.length ? <>Only to {hosts.map((h, n) => <span key={h}>{n > 0 && ', '}<code>{h}</code></span>)}: QA-Board never sends it anywhere else.</>
          : "The exact host names, separated by commas: jenkins.example.com, hooks.slack.com. QA-Board never sends it anywhere else."}>
        <InputGroup id="secret-hosts" value={form.hosts} onChange={e => update({ hosts: e.target.value })} placeholder="jenkins.example.com"
          className={Classes.MONOSPACE_TEXT} spellCheck={false} autoComplete="off"/>
      </FormGroup>
      <FormGroup label="Note" labelInfo="(optional)" labelFor="secret-note" helperText="What it is, who to ask to renew it.">
        <TextArea id="secret-note" value={form.note} onChange={e => update({ note: e.target.value })} fill rows={2} maxLength={500}/>
      </FormGroup>
      {error && <p className={Classes.INTENT_DANGER} role="alert" style={{ color: 'var(--qa-danger, #cd4246)', margin: 0 }}>{error}</p>}
    </DialogBody>
    <DialogFooter actions={<>
      <Button text="Cancel" onClick={onClose} variant="minimal"/>
      <Button text={editing ? "Save" : "Add the secret"} intent={Intent.PRIMARY} onClick={save} disabled={!can_save} loading={saving}/>
    </>}/>
  </Dialog>;
};

const Scope = ({ secret, project }) => {
  if (!secret.inherited) return <span className={Classes.TEXT_MUTED}>This project</span>;
  return <span>
    <span {...mono}>{secret.scope}/</span>
    {secret.overridden && <Tooltip content={`The project's own ${secret.name}, or a closer folder's, is used instead`}>
      <Tag minimal style={{ marginLeft: 6 }}>Not used</Tag>
    </Tooltip>}
    {!secret.overridden && secret.scope !== project && <span className={Classes.TEXT_MUTED}> (folder)</span>}
  </span>;
};

const SecretsTable = ({ data, project, onEdit, onDelete }) => {
  if (!data.secrets.length) return <p className={Classes.TEXT_MUTED} style={{ margin: '0 0 12px' }}>
    The project has no secrets{data.can_manage ? ': add one, then use it in qaboard.yaml.' : '. Its owners add them.'}
  </p>;
  return <HTMLTable compact striped style={{ width: '100%' }} aria-label="Secrets">
    <thead>
      <tr><th>Name</th><th>Sent to</th><th>Set for</th><th>Changed</th><th>Last used</th>{data.can_manage && <th><span className="qa-sr-only">Actions</span></th>}</tr>
    </thead>
    <tbody>
      {data.secrets.map(secret => <tr key={`${secret.scope}:${secret.name}`} style={secret.overridden ? { opacity: 0.6 } : undefined}>
        <td>
          <Tooltip content={`Copy ${reference_of(secret.name)}, for qaboard.yaml`}>
            <Button variant="minimal" size="small" icon="duplicate" aria-label={`Copy ${reference_of(secret.name)}`}
              onClick={() => copyWithToast(reference_of(secret.name), { what: reference_of(secret.name) })}/>
          </Tooltip>
          <strong {...mono}>{secret.name}</strong>
          {secret.note && <div className={Classes.TEXT_MUTED} style={{ maxWidth: 320 }}>{secret.note}</div>}
        </td>
        <td>{secret.hosts.map(host => <div key={host} {...mono}>{host}</div>)}</td>
        <td><Scope secret={secret} project={project}/></td>
        <td><Time iso={secret.updated_at}/>{secret.updated_by && <span className={Classes.TEXT_MUTED}> by {secret.updated_by}</span>}</td>
        <td><Time iso={secret.last_used_at}/>{secret.last_used_by && <span className={Classes.TEXT_MUTED}> by {secret.last_used_by}</span>}</td>
        {data.can_manage && <td style={{ whiteSpace: 'nowrap' }}>
          {secret.can_manage && <>
            <Button variant="minimal" size="small" icon="edit" text="Change" onClick={() => onEdit(secret)}/>
            <Button variant="minimal" size="small" icon="trash" intent={Intent.DANGER} aria-label={`Remove ${secret.name}`} onClick={() => onDelete(secret)}/>
          </>}
        </td>}
      </tr>)}
    </tbody>
  </HTMLTable>;
};

const Example = () => <pre className={Classes.CODE_BLOCK} style={{ maxWidth: 760, margin: '8px 0 0' }}>{`integrations:
- text: Send to the tuning bench
  webhook:
    url: https://bench.example.com/api/jobs
    method: POST
    headers:
      Authorization: "Bearer \${secrets.BENCH_TOKEN}"
    json:
      commit: "\${commit.id}"
- text: Windows build
  jenkins:
    build_url: https://jenkins.example.com/job/windows-build
    token: "\${secrets.JENKINS_JOB_TOKEN}"`}</pre>;

const GoodToKnow = ({ project }) => <section aria-label="Good to know">
  <Heading look={4}>How secrets are sent</Heading>
  <ul className="qa-good-to-know">
    <li>Write <code>{reference_of('NAME')}</code> in a webhook's <code>url</code>, <code>headers</code>, <code>params</code>, <code>json</code>,{' '}
      <code>data</code> or <code>auth</code>, or as a Jenkins job's <code>token</code>.</li>
    <li>Only the integrations of the <em>qaboard.yaml</em> of the project's reference branch use secrets: merge a new
      integration before you use it. A branch's can't, so that nobody sends your secrets elsewhere from a branch.</li>
    <li>The server puts the value in when it sends the request, only to the secret's hosts, and never follows a redirect
      with it. The browser never sees it, and it's removed from the answers people see.</li>
    <li>Only the project's developers click integrations that send secrets.</li>
    <li>Every change here, and every use, is in the project's <Link to={project_audit_page(project)}>audit log</Link>.</li>
  </ul>
</section>;

const ProjectSecrets = ({ project }) => {
  const queryClient = useQueryClient();
  const { data, isPending, error, refetch } = useQuery(projectSecretsQuery(project));
  const [editing, setEditing] = useState(null);
  const [deleting, setDeleting] = useState(null);
  if (isPending) return <Loading label="Loading the project's secrets"/>;
  if (!data) return error?.response?.status === 403
    ? <NotForViewers project={project} error={error}/>
    : <QueryError error={error} refetch={refetch} what="the project's secrets"/>;
  const remove = async () => {
    const secret = deleting;
    setDeleting(null);
    try {
      await deleteSecret(queryClient, project, secret.scope, secret.name);
      toaster.show({ message: `${secret.name} removed`, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });
    } catch (e) {
      toaster.show({ message: errorMessage(e), intent: Intent.DANGER, icon: 'error', timeout: 8000 });
    }
  };
  return <>
    <section aria-label="The project's secrets">
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 8 }}>
        <Heading look={4} style={{ margin: 0 }}>Of the project and its folders</Heading>
        {data.can_manage && <Button icon="add" text="Add a secret" intent={Intent.PRIMARY} onClick={() => setEditing('new')}/>}
      </div>
      <SecretsTable data={data} project={project} onEdit={setEditing} onDelete={setDeleting}/>
    </section>
    <section aria-label="Example">
      <Heading look={4}>Use them in qaboard.yaml</Heading>
      <Example/>
    </section>
    <GoodToKnow project={project}/>
    {editing && <SecretDialog isOpen project={project} secret={editing === 'new' ? null : editing} onClose={() => setEditing(null)}/>}
    <Alert isOpen={!!deleting} icon="trash" intent={Intent.DANGER} cancelButtonText="Cancel" confirmButtonText="Remove"
      onCancel={() => setDeleting(null)} onConfirm={remove}>
      {deleting && <p>Remove <strong>{deleting.name}</strong>? The integrations that use it will be refused until it's added again.</p>}
    </Alert>
  </>;
};

export const SecretsPage = () => {
  const { project } = useSelected();
  const { docs_root } = useSiteConfig();
  usePageTitle(join_title('Secrets', project_name(project)));
  return <Page>
    <ProjectAdminTabs project={project} current="secrets"/>
    <Heading look={2} level={1} style={{ marginBottom: 4 }}>Secrets</Heading>
    <p style={{ margin: '0 0 20px', maxWidth: 760 }}>
      Tokens and keys the integrations of <strong>{project}</strong> send, like a webhook's API token or a Jenkins job's
      trigger token, kept here rather than in your repository.{' '}
      <a href={docsUrl(docs_root ?? '/', DOCS)} target="_blank" rel="noopener noreferrer">Secrets docs</a>
    </p>
    <ProjectSecrets project={project}/>
  </Page>;
};

export default SecretsPage;
