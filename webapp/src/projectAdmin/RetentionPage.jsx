// /<project>/admin/retention: how long the project's results and its commits' artifacts are kept, what the next cleanup
// deletes, and who says so. Everyone who sees the project reads it, its owners change it, and admins override it.
// Subprojects inherit it. The server's rules: backend/backend/retention.py.
import { useState } from "react";
import { useQuery, useQueryClient, keepPreviousData } from "@tanstack/react-query";
import { Button, Classes, FormGroup, HTMLSelect, InputGroup, Intent, Radio, RadioGroup, Switch } from "@blueprintjs/core";
import styled from "styled-components";

import { Link } from "../router";
import { path_segment, useSelected } from "../selection";
import { useSiteConfig, useUser } from "../hooks";
import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { Time, formatDate } from "../settings/format";
import { formatBytes, number } from "../admin/jobs";
import { docsUrl } from "../admin/settings/SettingRow";
import { Loading, QueryError } from "../components/states";
import { Callout, Heading } from "../components/headings";
import { usePageTitle, join_title, project_name } from "../pageTitle";
import { ProjectAdminTabs } from "./ProjectAdminTabs";
import { project_audit_page, projectSettingsQuery, retentionPreviewQuery, saveRetention, saveRetentionOverride } from "./api";
import { FOREVER, WITH_RESULTS, days, duration_options, duration_text, form_from, kept_text, retention_from } from "./retention";


const DOCS = '/docs/storage/deleting-old-data';

// Below the fixed navbar, like the other Admin pages
const Page = styled.div`
  box-sizing: border-box;
  width: 100%;
  max-width: 1100px;
  min-width: 0;
  padding: 66px clamp(16px, 4%, 40px) 40px;

  section + section {
    margin-top: 28px;
  }
  h2.${Classes.HEADING} {
    margin-bottom: 8px;
  }
  form, .qa-text {
    max-width: 760px;
  }
  .qa-fields {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
    column-gap: 16px;
  }
`;

const retention_page = project => `/${path_segment(project)}/admin/retention`;
const plural = (count, word) => `${number(count)} ${word}${count === 1 ? '' : 's'}`;
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const showSuccess = message => toaster.show({ message, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });

// Who decides, overrides aside
const Source = ({ applies, project }) => {
  if (applies.source === 'parent') return <>inherited from <Link to={retention_page(applies.source_project)}>{applies.source_project}</Link></>;
  if (applies.source === 'project') return 'set for this project';
  if (applies.source === 'qaboard.yaml') return <>from <code>storage.garbage</code> in the <em>qaboard.yaml</em> of {applies.source_project === project ? 'this project' : <code>{applies.source_project}</code>}, until someone saves it here or the next cleanup</>;
  return "the server's default";
};

export const Override = ({ override, project }) => <Callout intent={Intent.WARNING} icon="shield" compact style={{ maxWidth: 760, marginBottom: 12 }} title="Set by the server's administrators">
  {override.results && <>Results: {kept_text(override.results).toLowerCase()}. </>}
  {override.artifacts && <>Artifacts: {override.artifacts === WITH_RESULTS ? 'deleted with the results' : kept_text(override.artifacts).toLowerCase()}. </>}
  It replaces what the project's owners choose{override.project !== project && <>, and was set for <Link to={retention_page(override.project)}>{override.project}</Link></>}.
  {override.reason && <div>Reason: {override.reason}</div>}
  {override.by && <div className={Classes.TEXT_MUTED}>{override.by}, <Time iso={override.at}/></div>}
</Callout>;

const Applies = ({ retention, project }) => {
  const { applies, override } = retention;
  if (applies.error) return <Callout intent={Intent.WARNING} compact style={{ maxWidth: 760 }} title="Nothing is deleted in this project">
    QA-Board can't tell how long to keep its results: {applies.error}. Its owners can choose below.
  </Callout>;
  return <>
    {override && <Override override={override} project={project}/>}
    <ul className={`${Classes.LIST} ${Classes.LIST_UNSTYLED} qa-text`} style={{ margin: 0 }}>
      <li>Runs' files: <strong>{kept_text(applies.results)}</strong>.{applies.results !== FOREVER && ' The runs stay listed, as deleted.'}</li>
      <li>Commits' artifacts: <strong>{kept_text(applies.artifacts)}</strong>
        {applies.artifacts !== FOREVER && applies.keep_artifacts.length > 0 && <>, but <code>{applies.keep_artifacts.join(', ')}</code></>}.</li>
      <li>Always kept: milestones, runs in progress, and {applies.reference_branch ? "the reference branch's latest commit" : "the commits of the reference branch"}.</li>
    </ul>
    <p className={Classes.TEXT_MUTED} style={{ margin: '8px 0 0' }}>
      {override ? 'Without the override, it would be ' : 'It is '}<Source applies={applies} project={project}/>.
      {applies.capped && !override && <> This server keeps results at most {duration_text(retention.server.max)}.</>}
    </p>
  </>;
};

// What the next cleanup deletes, with the settings saved (`retention` is undefined) or those being edited
export const Preview = ({ project, retention, edited }) => {
  const { is_logged } = useUser();
  const { data, isPending, error, isFetching } = useQuery({ ...retentionPreviewQuery(project, retention), enabled: !!is_logged, placeholderData: keepPreviousData });
  if (!is_logged) return null;
  if (error) return <p className={Classes.TEXT_MUTED}>Can't tell what would be deleted: {errorMessage(error)}</p>;
  if (isPending) return <p className={Classes.TEXT_MUTED}>Counting what would be deleted…</p>;
  const { deletes, cleanup } = data;
  const nothing = !!deletes && !deletes.runs && !deletes.artifacts;
  return <div data-testid="retention-preview" aria-live="polite" style={{ opacity: isFetching ? 0.6 : 1 }}>
    {!deletes ? <p style={{ margin: 0 }}>Nothing is deleted: {data.error ?? 'the project has no results'}.</p> : <p style={{ margin: 0 }}>
      {edited ? 'With these settings, the' : 'The'} next cleanup {nothing ? <strong>deletes nothing</strong> : <>deletes{' '}
        <strong>{[
          deletes.runs > 0 && `the files of ${plural(deletes.runs, 'run')}`,
          deletes.artifacts > 0 && `the artifacts of ${plural(deletes.artifacts, 'commit')}`,
        ].filter(Boolean).join(' and ')}</strong>
        {deletes.bytes > 0 && <>, {formatBytes(deletes.bytes)} of runs{deletes.runs_unmeasured > 0 && ` (${number(deletes.runs_unmeasured)} of unknown size)`}</>}
        {deletes.newest && <>, up to those last used on {formatDate(deletes.newest)}</>}</>}.
      {deletes.milestone_batches_kept > 0 && <> It keeps {number(deletes.milestone_batches_kept)} old {deletes.milestone_batches_kept === 1 ? 'batch that is a milestone' : 'batches that are milestones'}.</>}
    </p>}
    <p className={Classes.TEXT_MUTED} style={{ margin: '4px 0 0' }}>
      {cleanup
        ? <>Cleanups run {cleanup.when}{cleanup.next_run_at && <>, next <Time iso={cleanup.next_run_at}/></>}.</>
        : <>No cleanup is scheduled on this server: nothing is deleted until its administrators run one.</>}
    </p>
  </div>;
};

const ArtifactsSelect = ({ options, ...props }) => <HTMLSelect fill {...props}>
  <option value={WITH_RESULTS}>As long as the results</option>
  {options.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
</HTMLSelect>;

const DurationSelect = ({ options, empty, ...props }) => <HTMLSelect fill {...props}>
  <option value="">{empty}</option>
  {options.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
</HTMLSelect>;

// Saves, and says what the server refused
const useSave = () => {
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  const save = (promise, message, then) => {
    setSaving(true);
    setError(null);
    promise()
      .then(settings => { then?.(settings); showSuccess(message); })
      .catch(error => setError(errorMessage(error)))
      .finally(() => setSaving(false));
  };
  return { saving, error, setError, save };
};

export const RetentionEditor = ({ project, retention }) => {
  const queryClient = useQueryClient();
  const saved = form_from(retention.own);
  const [form, setForm] = useState(saved);
  const { saving, error, setError, save } = useSave();
  // Another owner saved: a form nobody touched follows
  const [base, setBase] = useState(saved);
  if (!same(base, saved)) {
    setBase(saved);
    if (same(form, base)) setForm(saved);
  }
  const { inherited, server, override } = retention;
  const to_save = retention_from(form);
  const changed = !same(to_save, retention_from(saved));
  const update = changes => setForm(form => ({ ...form, ...changes }));
  const inherited_from = inherited.source === 'server' ? "The server's default" : `Like ${inherited.source_project}`;
  // choosing starts from what applies
  const choose = inherit => update(inherit || retention.own ? { inherit } : {
    inherit, results: inherited.source === 'server' ? '' : inherited.results, artifacts: inherited.artifacts,
    keep_artifacts: inherited.keep_artifacts.join(', '), reference_branch: inherited.reference_branch,
  });

  return <form aria-label="Retention of the project" onSubmit={event => {
    event.preventDefault();
    if (changed && !saving) save(() => saveRetention(queryClient, project, to_save), 'Saved how long results are kept', settings => setForm(form_from(settings.retention.own)));
  }}>
    <RadioGroup selectedValue={form.inherit ? 'inherit' : 'own'} onChange={e => choose(e.currentTarget.value === 'inherit')}>
      <Radio value="inherit" labelElement={<>{inherited_from}: results {inherited.results === FOREVER ? 'forever' : `for ${duration_text(inherited.results)}`}, artifacts {inherited.artifacts === FOREVER ? 'forever' : `for ${duration_text(inherited.artifacts)}`}</>}/>
      <Radio value="own" label="Choose for this project and its subprojects"/>
    </RadioGroup>
    {!form.inherit && <>
      <div className="qa-fields">
        <FormGroup label="Keep results for" labelFor="retention-results" helperText="After the last run of their commit.">
          <DurationSelect id="retention-results" value={form.results} onChange={e => update({ results: e.target.value })}
            empty={`The server's default (${server.default === FOREVER ? 'forever' : duration_text(server.default)})`}
            options={duration_options({ max: server.max, saved: form.results })}/>
        </FormGroup>
        <FormGroup label="Keep artifacts for" labelFor="retention-artifacts" helperText="Without them, runs can't be redone, unless your CI rebuilds them.">
          <ArtifactsSelect id="retention-artifacts" value={form.artifacts} onChange={e => update({ artifacts: e.target.value })}
            options={duration_options({ max: server.max, saved: form.artifacts })}/>
        </FormGroup>
      </div>
      {form.artifacts !== FOREVER && <FormGroup label="Artifacts to always keep" labelFor="retention-keep" helperText="Groups of qaboard.yaml's artifacts, paths or patterns, comma-separated.">
        <InputGroup id="retention-keep" value={form.keep_artifacts} placeholder="e.g. coverage_report, build/*.html" onChange={e => update({ keep_artifacts: e.target.value })}/>
      </FormGroup>}
      <Switch checked={form.reference_branch} onChange={() => update({ reference_branch: !form.reference_branch })} label="Also delete old results on the reference branch (its latest commit is kept)"/>
    </>}
    {changed && <Callout compact icon="eye-open" intent={override ? undefined : Intent.PRIMARY} style={{ margin: '4px 0 12px' }}>
      {override ? "Saved for when the administrators remove their override." : <Preview project={project} retention={to_save} edited/>}
    </Callout>}
    {error && <Callout intent={Intent.DANGER} compact style={{ marginBottom: 12 }}>{error}</Callout>}
    <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
      <Button type="submit" intent={Intent.PRIMARY} text="Save" disabled={!changed} loading={saving}/>
      {changed && <Button variant="minimal" text="Cancel" onClick={() => { setForm(saved); setError(null); }}/>}
      {retention.own_updated?.by && <span className={Classes.TEXT_MUTED}>Changed by {retention.own_updated.by}, <Time iso={retention.own_updated.at}/></span>}
    </div>
  </form>;
};

// Admins only
export const OverrideEditor = ({ project, retention }) => {
  const queryClient = useQueryClient();
  const own = retention.override?.project === project ? retention.override : null;
  const saved = { results: own?.results ?? '', artifacts: own?.artifacts ?? '', reason: own?.reason ?? '' };
  const [form, setForm] = useState(saved);
  const { saving, error, save } = useSave();
  const update = changes => setForm(form => ({ ...form, ...changes }));
  const { results, artifacts, reason } = form;
  const send = (override, message) => save(() => saveRetentionOverride(queryClient, project, override), message, () => !override && setForm({ results: '', artifacts: '', reason: '' }));
  return <form aria-label="Administrators' override" onSubmit={event => {
    event.preventDefault();
    send({ results: results || null, artifacts: artifacts || null, reason }, 'Overrode how long results are kept');
  }}>
    <p style={{ margin: '0 0 12px' }}>
      Replaces what the owners of {project} and its subprojects choose, even past the server's maximum. Everyone who sees the project sees it.
    </p>
    <div className="qa-fields">
      <FormGroup label="Results" labelFor="override-results">
        <DurationSelect id="override-results" value={results} onChange={e => update({ results: e.target.value })} empty="As the owners choose" options={duration_options({ saved: results })}/>
      </FormGroup>
      <FormGroup label="Artifacts" labelFor="override-artifacts">
        <HTMLSelect id="override-artifacts" fill value={artifacts} onChange={e => update({ artifacts: e.target.value })}>
          <option value="">As the owners choose</option>
          <option value={WITH_RESULTS}>As long as the results</option>
          {duration_options({ saved: artifacts }).map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
        </HTMLSelect>
      </FormGroup>
    </div>
    <FormGroup label="Reason" labelFor="override-reason" helperText="Shown to the project.">
      <InputGroup id="override-reason" value={reason} maxLength={500} onChange={e => update({ reason: e.target.value })}/>
    </FormGroup>
    {results && days(results) < days(retention.applies.results) && <Callout intent={Intent.WARNING} compact style={{ marginBottom: 12 }}>
      Shorter than now: the next cleanup deletes more of the project's results.
    </Callout>}
    {error && <Callout intent={Intent.DANGER} compact style={{ marginBottom: 12 }}>{error}</Callout>}
    <div style={{ display: 'flex', gap: 8 }}>
      <Button type="submit" text="Override" icon="shield" loading={saving} disabled={same(form, saved) || (!results && !artifacts)}/>
      {own && <Button variant="minimal" intent={Intent.DANGER} text="Remove the override" disabled={saving} onClick={() => send(null, 'Removed the override')}/>}
    </div>
  </form>;
};

const ProjectRetention = ({ project }) => {
  const { data, isPending, error, refetch } = useQuery(projectSettingsQuery(project));
  const user = useUser();
  if (isPending) return <Loading label="Loading how long results are kept"/>;
  if (!data) return <QueryError error={error} refetch={refetch} what="how long results are kept"/>;
  const { retention, can_manage } = data;
  if (!retention) return <Callout compact style={{ maxWidth: 760 }}>This server doesn't say how long results are kept: it needs an upgrade.</Callout>;
  return <>
    <section aria-label="What applies">
      <Heading look={4}>What applies</Heading>
      <Applies retention={retention} project={project}/>
      {!retention.applies.error && <div className="qa-text" style={{ marginTop: 12 }}><Preview project={project}/></div>}
    </section>
    <section aria-label="Change it">
      <Heading look={4}>Change it</Heading>
      {can_manage
        ? <RetentionEditor key={project} project={project} retention={retention}/>
        : <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>Only the project's <Link to={`/${path_segment(project)}/access`}>owners</Link> change it. To keep a batch, save it as a milestone.</p>}
    </section>
    {user?.is_admin && <section aria-label="Override it, as an administrator">
      <Heading look={4}>Override it, as an administrator</Heading>
      <OverrideEditor key={project} project={project} retention={retention}/>
    </section>}
    {can_manage && <p className={Classes.TEXT_MUTED} style={{ marginTop: 28 }}>
      Every change here is in the project's <Link to={project_audit_page(project)}>audit log</Link>.
    </p>}
  </>;
};

export const RetentionPage = () => {
  const { project } = useSelected();
  const { docs_root } = useSiteConfig();
  usePageTitle(join_title('Retention', project_name(project)));
  return <Page>
    <ProjectAdminTabs project={project} current="retention"/>
    <Heading look={2} level={1} style={{ marginBottom: 4 }}>Retention</Heading>
    <p style={{ margin: '0 0 20px', maxWidth: 760, overflowWrap: 'anywhere' }}>
      How long the results of <strong>{project}</strong> and its commits' artifacts are kept.{' '}
      <a href={docsUrl(docs_root ?? '/', DOCS)} target="_blank" rel="noopener noreferrer">Deleting old data docs</a>
    </p>
    <ProjectRetention project={project}/>
  </Page>;
};

export default RetentionPage;
