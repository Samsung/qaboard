// The buckets of a scope (a project, or for admins a group "team-a/" or "*"), and the guided form that connects one:
// where it is, its credentials, the exact policy to copy in the cloud's console, a connection test step by step.
// Used by the project's Admin → Storage page and by Admin → Storage → Buckets.
// Secrets are typed, sent, and never shown again: the server only says whether it has one.
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert, Button, Checkbox, Classes, Collapse, Dialog, DialogBody, DialogFooter, FormGroup, HTMLSelect, Icon, InputGroup,
  Intent, Radio, RadioGroup, Switch, Tag, Tooltip,
} from "@blueprintjs/core";
import styled from "styled-components";

import { errorMessage, errorReason, isAbort } from "../../api/http";
import { toaster } from "../../toaster";
import { copyWithToast } from "../../utils/clipboard";
import { Time } from "../../settings/format";
import { Loading, QueryError } from "../../components/states";
import { projectStorageQuery, previewBucket, saveBucket, changeBucket, disconnectBucket, binary_size, scope_text, is_project_scope } from "./api";
import { Callout } from "../../components/headings";
import { useExportDestinations } from "../../hooks";


export const providers = [
  { value: 'aws', label: "Amazon S3" },
  { value: 'r2', label: "Cloudflare R2" },
  { value: 's3', label: "S3-compatible (MinIO, Ceph, Garage, …)" },
];
const provider_label = provider => providers.find(p => p.value === provider)?.label ?? provider;

const showSuccess = message => toaster.show({ message, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });
const showError = message => toaster.show({ message, intent: Intent.DANGER, icon: 'error', timeout: 8000 });

// The server's sentences quote commands with backticks: "like `qa` does"
const withCode = text => String(text ?? '').split('`').map((part, index) => index % 2 ? <code key={index}>{part}</code> : part);

const mono = { className: Classes.MONOSPACE_TEXT, style: { overflowWrap: 'anywhere' } };


// ------------------------------------------------------------------
// The connection test's steps: the first that fails stops it, with what to fix
const Steps = styled.ol`
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  > li {
    display: flex;
    gap: 8px;
    align-items: baseline;
    padding: 2px 0;
  }
  .qa-step-error {
    margin: 2px 0 0;
    font-size: 12px;
    overflow-wrap: anywhere;
  }
  .qa-step-hint {
    margin: 4px 0 2px;
    font-weight: 600;
  }
`;

export const TestSteps = ({ test, title }) => {
  if (!test) return null;
  const steps = test.steps ?? [];
  return <Callout
    intent={test.ok ? Intent.SUCCESS : Intent.DANGER}
    icon={null}
    compact
    role="status"
    aria-label="Connection test"
    title={title ?? (test.ok ? "The connection works" : "The connection test failed")}
    style={{ marginBottom: 12 }}
  >
    <Steps>
      {steps.map(step => <li key={step.id} data-ok={step.ok ? 'yes' : 'no'}>
        <Icon icon={step.ok ? 'tick-circle' : 'error'} intent={step.ok ? Intent.SUCCESS : Intent.DANGER} aria-label={step.ok ? 'Passed' : 'Failed'}/>
        <div style={{ minWidth: 0 }}>
          <div>{withCode(step.label)}</div>
          {!step.ok && step.hint && <p className="qa-step-hint">{withCode(step.hint)}</p>}
          {!step.ok && step.error && <p className={`${Classes.MONOSPACE_TEXT} qa-step-error`}>{step.error}</p>}
        </div>
      </li>)}
    </Steps>
  </Callout>;
};


// ------------------------------------------------------------------
// JSON to paste in the cloud's console
const Code = styled.pre`
  margin: 0;
  max-height: 220px;
  overflow: auto;
  font-size: 12px;
  white-space: pre;
`;

const PolicyBlock = ({ label, what, json, children }) => {
  const text = JSON.stringify(json, null, 2);
  return <div style={{ marginBottom: 12 }}>
    <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 4 }}>
      <strong>{label}</strong>
      <Button size="small" variant="outlined" icon="duplicate" text="Copy" aria-label={`Copy ${what}`} style={{ marginLeft: 'auto' }} onClick={() => copyWithToast(text, { what })}/>
    </div>
    {children}
    <Code className={Classes.CODE_BLOCK} aria-label={label} tabIndex={0}>{text}</Code>
  </div>;
};


// ------------------------------------------------------------------
// The form
const Step = styled.fieldset`
  margin: 0 0 18px;
  padding: 0;
  border: 0;
  min-width: 0;
  > legend {
    padding: 0;
    margin-bottom: 8px;
    font-weight: 600;
    font-size: 15px;
  }
  .qa-step-number {
    display: inline-block;
    width: 22px;
    height: 22px;
    margin-right: 8px;
    border-radius: 50%;
    border: 1px solid var(--qa-border);
    text-align: center;
    line-height: 20px;
    font-size: 12px;
  }
  .qa-columns {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
    gap: 0 12px;
  }
  .${Classes.FORM_GROUP} {
    margin-bottom: 10px;
  }
  .qa-note {
    margin: 0 0 8px;
    font-size: 12px;
  }
`;

const Legend = ({ number, children }) => <legend><span className="qa-step-number" aria-hidden="true">{number}</span>{children}</legend>;

const form_of = (bucket, server) => {
  const first_endpoint = (server.endpoints ?? []).find(endpoint => endpoint !== '*');
  return {
    provider: bucket?.provider ?? 'aws',
    endpoint: bucket?.endpoint ?? first_endpoint ?? '',
    bucket: bucket?.bucket ?? '',
    prefix: (bucket?.prefix ?? '').replace(/\/$/, ''),
    region: bucket?.region ?? '',
    credentials: bucket?.credentials ?? 'keys',
    access_key_id: bucket?.access_key_id ?? '',
    // never filled from the server: it doesn't send secrets
    secret_access_key: '',
    role_arn: bucket?.role_arn ?? '',
    checksums: bucket?.checksums ?? true,
    delete: bucket?.delete ?? true,
    // large downloads straight from the bucket to browsers: off unless owners say their users reach it
    redirect_downloads: bucket?.redirect_downloads ?? false,
    // null: the server's default (server.default_max_file_size)
    max_file_size: bucket?.max_file_size ?? null,
    // what a TB costs per month there, as text while it is typed: for cost estimates (the project's quotas)
    price_per_tb_month: bucket?.price_per_tb_month != null ? String(bucket.price_per_tb_month) : '',
    addressing: bucket?.addressing ?? '',
    // runs' files, commits' artifacts, exports, one or several: buckets from before purposes are for runs
    purposes: bucket?.purposes ?? ['runs'],
  };
};

// What a bucket is for (backend/buckets.py PURPOSES), in this order: `noun` in "receives new runs", `long` in "For: runs' files"
const purposes = [
  { value: 'runs', label: "Runs' files", noun: 'runs', long: "runs' files", help: <>What <code>qa run</code> and the SDK send.</> },
  { value: 'artifacts', label: "Commits' artifacts", noun: 'artifacts', long: "commits' artifacts", help: <>What <code>qa save-artifacts</code> sends: the code and binaries batches started from QA-Board run. They usually need to stay longer than runs' files.</> },
  { value: 'exports', label: "Exports", noun: 'exports', long: 'exports', help: <>Everyone who can open the project can export here ("The project's bucket"): QA-Board writes in <code>exports/</code>. People download with their own access to the bucket: give them read access to <code>exports/</code>. Its lifecycle rules decide how long files stay.</> },
  { value: 'inputs', label: "Inputs", noun: 'inputs', long: 'inputs (read only)', help: <>The inputs your runs read are there: name them by URL, <code>inputs.database: s3://bucket/folder</code> in qaboard.yaml. QA-Board only reads them: it shows them in the viewers and the Inputs page, lists a batch's tests, and gives <code>qa</code> what it downloads to run. Everyone who can open the project can see the files under the folder. A project can connect several.</> },
];
// what QA-Board writes to a bucket: not inputs, which it only reads (backend/buckets.py WRITTEN_PURPOSES)
const written = bucket_purposes => (bucket_purposes?.length ? bucket_purposes : ['runs']).filter(purpose => purpose !== 'inputs');
export const read_only = bucket => written(bucket.purposes).length === 0;
const reads_inputs = bucket => !!bucket.purposes?.includes('inputs');
// a bucket's purposes, in purposes' order: buckets from before purposes are for runs
const purposes_of = bucket_purposes => purposes.filter(purpose => (bucket_purposes?.length ? bucket_purposes : ['runs']).includes(purpose.value));
const and_list = words => words.length < 2 ? words.join('') : `${words.slice(0, -1).join(', ')} and ${words[words.length - 1]}`;
// "runs", "artifacts", "runs and artifacts", "runs, artifacts and exports": what a bucket receives
export const purpose_text = bucket => and_list(purposes_of(written(bucket.purposes)).map(purpose => purpose.noun));
const purpose_long_text = bucket => and_list(purposes_of(bucket.purposes).map(purpose => purpose.long));

// null without a price: no cost estimate
const price_of = text => {
  const price = Number(String(text ?? '').trim().replace(',', '.'));
  return String(text ?? '').trim() === '' || !Number.isFinite(price) || price < 0 ? null : price;
};

// What the server gets. A secret left empty isn't sent: the server keeps the one it has.
export const body_of = (scope, form, bucket) => {
  const aws = form.provider === 'aws';
  return {
    scope: scope.trim(),
    ...(bucket?.id != null ? { id: bucket.id } : {}),
    provider: form.provider,
    bucket: form.bucket.trim(),
    prefix: form.prefix.trim(),
    region: form.region.trim(),
    endpoint: aws ? '' : form.endpoint.trim(),
    addressing: form.addressing,
    credentials: form.credentials,
    ...(form.credentials === 'keys' ? { access_key_id: form.access_key_id.trim(), ...(form.secret_access_key ? { secret_access_key: form.secret_access_key } : {}) } : {}),
    ...(form.credentials === 'role' ? { role_arn: form.role_arn.trim() } : {}),
    checksums: form.checksums,
    delete: form.delete,
    redirect_downloads: !!form.redirect_downloads,
    ...(form.max_file_size != null ? { max_file_size: form.max_file_size } : {}),
    // null removes a price the bucket had
    ...(price_of(form.price_per_tb_month) != null || bucket?.price_per_tb_month != null ? { price_per_tb_month: price_of(form.price_per_tb_month) } : {}),
    purposes: form.purposes,
  };
};

// What owners choose as their bucket's largest file, under what the server allows. Up to 1 TiB: a day to send at
// 100 Mbit/s, past what a run's file is meant to be (the API takes up to server.max_object_size)
const file_sizes = [100 * 1024 ** 2, 500 * 1024 ** 2, 1024 ** 3, 2 * 1024 ** 3, 5 * 1024 ** 3, 20 * 1024 ** 3, 50 * 1024 ** 3, 100 * 1024 ** 3, 500 * 1024 ** 3, 1024 ** 4];

// The policies for what the form holds, asked a moment after the last key stroke: {data} or {error}, null while
// there is nothing to show
const usePreview = body => {
  const key = body ? JSON.stringify(body) : null;
  const [preview, setPreview] = useState(null);
  useEffect(() => {
    if (!key) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      previewBucket(JSON.parse(key), { signal: controller.signal })
        .then(data => setPreview({ key, data }))
        .catch(error => { if (!isAbort(error)) setPreview({ key, error: errorMessage(error) }); });
    }, 350);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [key]);
  return preview?.key === key ? preview : null;
};

// `bucket`: the one to change, else connects one. `scope`: who it is for; `scopeEditable`: admins type it.
// `admin`: the server's administrators can also use the server's own credentials.
export const BucketForm = ({ scope: given_scope, scopeEditable = false, server, bucket = null, admin = false, onClose, onSaved }) => {
  // the export dialog offers buckets only when the server's admins turn them on (storage.export_destinations)
  const buckets_offered = useExportDestinations().includes('bucket');
  const queryClient = useQueryClient();
  const editing = bucket?.id != null;
  const [scope, setScope] = useState(given_scope ?? '');
  const [form, setForm] = useState(() => form_of(bucket, server));
  const [advanced, setAdvanced] = useState(() => !!bucket && (!bucket.checksums || !bucket.delete || !!bucket.redirect_downloads || !!bucket.addressing));
  const [busy, setBusy] = useState(null);  // test | save
  const [test, setTest] = useState(null);
  const [refused, setRefused] = useState(false);  // the server tested before saving, and didn't save
  const [error, setError] = useState(null);
  // the buttons are under a long form: show what they answered
  const result = useRef(null);
  useEffect(() => {
    if (test || error) result.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
  }, [test, error]);
  // the test's result is about what was sent: a change forgets it
  const update = changes => {
    setForm(form => ({ ...form, ...changes }));
    setTest(null);
    setError(null);
  };

  const listed = server.endpoints.filter(endpoint => endpoint !== '*');
  const any_endpoint = server.endpoints.includes('*');
  const other_storages = any_endpoint || listed.length > 0 || (editing && bucket.provider !== 'aws');
  const aws = form.provider === 'aws';
  const setProvider = provider => update({
    provider,
    // roles are AWS's
    ...(provider !== 'aws' && form.credentials === 'role' ? { credentials: 'keys' } : {}),
    ...(provider !== 'aws' && !form.endpoint ? { endpoint: listed[0] ?? '' } : {}),
  });

  // the secret stays the saved one only with the key it goes with
  const keeps_secret = editing && !!bucket.has_secret && bucket.credentials === 'keys' && form.access_key_id.trim() === (bucket.access_key_id ?? '');
  const located = !!scope.trim() && !!form.bucket.trim() && (aws ? !!form.region.trim() : !!form.endpoint.trim());
  const complete = located && (
    form.credentials === 'keys' ? !!form.access_key_id.trim() && (!!form.secret_access_key || keeps_secret)
    : form.credentials === 'role' ? !!form.role_arn.trim()
    : true
  );
  const body = body_of(scope, form, bucket);
  // what the policies depend on: not the keys, which the preview never needs
  const preview = usePreview(located
    ? { scope: body.scope, ...(editing ? { id: bucket.id } : {}), provider: body.provider, bucket: body.bucket, prefix: body.prefix, region: body.region, endpoint: body.endpoint, credentials: body.credentials, ...(body.role_arn ? { role_arn: body.role_arn } : {}), delete: body.delete }
    : null);

  const send = dry_run => {
    if (busy || !complete) return;
    setBusy(dry_run ? 'test' : 'save');
    setError(null);
    setRefused(false);
    saveBucket(queryClient, dry_run ? { ...body, dry_run: true } : body)
      .then(data => {
        setTest(data?.test ?? null);
        if (!data?.saved) return;
        showSuccess(editing ? `Saved ${data.bucket?.url ?? 'the bucket'}` : read_only(form)
          ? `Connected ${data.bucket?.url ?? 'the bucket'}: QA-Board reads the inputs there. Name them ${data.bucket?.url ?? 's3://…'}… in qaboard.yaml (inputs.database).`
          : `Connected ${data.bucket?.url ?? 'the bucket'}: new ${purpose_text(form)} go there`);
        onSaved?.(data);
        onClose();
      })
      .catch(error => {
        // 422: the test failed, nothing was saved. 400: what to fix in the form.
        const failed = error?.response?.data?.test ?? null;
        setTest(failed);
        setRefused(!!failed && !dry_run);
        setError(failed ? null : errorMessage(error));
      })
      .finally(() => setBusy(null));
  };
  const submit = event => {
    event.preventDefault();
    send(false);
  };

  const standard = server.default_max_file_size ?? 5 * 1024 ** 3;
  const largest = server.max_object_size ?? standard;
  const size_choices = [...new Set([...file_sizes, standard, ...(form.max_file_size != null ? [form.max_file_size] : [])])].filter(size => size <= largest).sort((a, b) => a - b);
  const where = form.bucket.trim() ? `s3://${form.bucket.trim()}/${form.prefix.trim().replace(/^\/+|\/+$/g, '')}${form.prefix.trim() ? '/' : ''}` : null;

  return <form onSubmit={submit} noValidate aria-label={editing ? "Change the bucket" : "Connect a bucket"} autoComplete="off">
    <DialogBody>
      {scopeEditable && <FormGroup
        label="For the projects"
        labelFor="bucket-scope"
        helperText={<>A group's projects (<code>team-a/</code>), all projects (<code>*</code>) or a project's id. A project's own bucket wins over its group's, a group's over everyone's.</>}
      >
        <InputGroup id="bucket-scope" value={scope} onChange={e => { setScope(e.target.value); setTest(null); setError(null); }} placeholder="team-a/" className={Classes.MONOSPACE_TEXT} spellCheck={false} autoFocus/>
      </FormGroup>}

      <FormGroup label="What this bucket is for" helperText={form.purposes.includes('artifacts')
        ? <>The manifests, qaboard.yaml and the batch files stay on the server, which reads them. Artifacts already saved stay where they are.</>
        : form.purposes.includes('runs') ? <>Commits' artifacts stay where they are: on the QA-Board server, unless another bucket takes them.</> : null}>
        <div role="group" aria-label="What this bucket is for">
          {purposes.map(purpose => {
            // at least one
            const last = form.purposes.length === 1 && form.purposes.includes(purpose.value);
            return <Checkbox key={purpose.value} inline checked={form.purposes.includes(purpose.value)} disabled={last}
              labelElement={<Tooltip content="A bucket is for at least one thing" disabled={!last} placement="top"><span>{purpose.label}</span></Tooltip>}
              // inputs are apart: a bucket QA-Board only reads is never also where it writes
              onChange={e => update({ purposes: purpose.value === 'inputs' && e.target.checked ? ['inputs']
                : purposes.map(p => p.value).filter(value => value !== 'inputs' || purpose.value === 'inputs').filter(value => value === purpose.value ? e.target.checked : form.purposes.includes(value)) })}/>;
          })}
        </div>
        {purposes_of(form.purposes).map(purpose => <p key={purpose.value} className={`${Classes.TEXT_MUTED} qa-note`} style={{ margin: 0 }}>{purpose.help}</p>)}
        {form.purposes.includes('exports') && !buckets_offered && <p className="qa-note" style={{ margin: '4px 0 0' }}>
          This server doesn't offer exports to buckets: the export dialog shows this bucket once its administrators add <code>bucket</code> to <strong>Export destinations</strong> (Admin → Settings → Storage).
        </p>}
      </FormGroup>

      <Step>
        <Legend number={1}>Where is the bucket?</Legend>
        <RadioGroup label="Provider" name="bucket-provider" selectedValue={form.provider} onChange={e => setProvider(e.currentTarget.value)}>
          {providers.map(provider => <Radio key={provider.value} value={provider.value} label={provider.label} disabled={provider.value !== 'aws' && !other_storages}/>)}
        </RadioGroup>
        {!other_storages && <p className={`${Classes.TEXT_MUTED} qa-note`}>
          This server only connects to the storages its administrators listed, and none is yet: for Cloudflare R2 or
          another S3-compatible storage, ask them to list its endpoint in <code>QABOARD_BUCKET_ENDPOINTS</code>.
        </p>}
        {!aws && <FormGroup
          label="Endpoint"
          labelFor="bucket-endpoint"
          helperText={any_endpoint
            ? <>The storage's public <code>https://</code> URL, e.g. <code>https://&lt;account id&gt;.r2.cloudflarestorage.com</code>.</>
            : <>The storages this server connects to. Another one? Ask the server's administrators to list it in <code>QABOARD_BUCKET_ENDPOINTS</code>.</>}
        >
          {any_endpoint
            ? <>
              <InputGroup id="bucket-endpoint" value={form.endpoint} onChange={e => update({ endpoint: e.target.value })} placeholder="https://s3.example.com" list="bucket-endpoints" className={Classes.MONOSPACE_TEXT} spellCheck={false}/>
              <datalist id="bucket-endpoints">{listed.map(endpoint => <option key={endpoint} value={endpoint}>{endpoint}</option>)}</datalist>
            </>
            : <HTMLSelect id="bucket-endpoint" fill value={form.endpoint} onChange={e => update({ endpoint: e.target.value })}
              options={[...new Set([...listed, ...(form.endpoint ? [form.endpoint] : [])])]}/>}
        </FormGroup>}
        <div className="qa-columns">
          <FormGroup label="Bucket name" labelFor="bucket-name" helperText={editing ? "Runs say where their files are: it can't change. Connect another bucket instead." : "Just the name, without s3://"}>
            <InputGroup id="bucket-name" value={form.bucket} onChange={e => update({ bucket: e.target.value })} disabled={editing} placeholder="my-team-results" className={Classes.MONOSPACE_TEXT} spellCheck={false} autoFocus={!scopeEditable && !editing}/>
          </FormGroup>
          <FormGroup label="Folder in the bucket" labelInfo="(optional)" labelFor="bucket-prefix" helperText={editing ? null : read_only(form) ? "QA-Board only reads the files under it, and everyone who can open the project can see them." : "QA-Board only touches the files under it."}>
            <InputGroup id="bucket-prefix" value={form.prefix} onChange={e => update({ prefix: e.target.value })} disabled={editing} placeholder="qaboard" className={Classes.MONOSPACE_TEXT} spellCheck={false}/>
          </FormGroup>
          <FormGroup label="Region" labelInfo={aws ? null : "(optional)"} labelFor="bucket-region">
            <InputGroup id="bucket-region" value={form.region} onChange={e => update({ region: e.target.value })} placeholder={aws ? "eu-west-1" : form.provider === 'r2' ? "auto" : "us-east-1"} className={Classes.MONOSPACE_TEXT} spellCheck={false}/>
          </FormGroup>
        </div>
      </Step>

      <Step>
        <Legend number={2}>Credentials</Legend>
        <RadioGroup name="bucket-credentials" aria-label="Credentials" selectedValue={form.credentials} onChange={e => update({ credentials: e.currentTarget.value })}>
          <Radio value="keys" label="Access key"/>
          {aws && <Radio value="role" label="IAM role: no secret to store, the server assumes the role" disabled={!server.identity && form.credentials !== 'role'}/>}
          {admin && <Radio value="server" label="The server's own credentials"/>}
        </RadioGroup>
        {aws && !server.identity && <p className={`${Classes.TEXT_MUTED} qa-note`}>
          IAM roles can't be used: this server has no AWS identity to assume roles with.
        </p>}
        {form.credentials === 'keys' && <div className="qa-columns">
          <FormGroup label="Access key id" labelFor="bucket-access-key-id">
            <InputGroup id="bucket-access-key-id" value={form.access_key_id} onChange={e => update({ access_key_id: e.target.value })} placeholder={aws ? "AKIA…" : ""} className={Classes.MONOSPACE_TEXT} spellCheck={false} autoComplete="off"/>
          </FormGroup>
          <FormGroup label="Secret access key" labelFor="bucket-secret" helperText="Stored encrypted, and never shown again.">
            <InputGroup id="bucket-secret" type="password" value={form.secret_access_key} onChange={e => update({ secret_access_key: e.target.value })} placeholder={keeps_secret ? "unchanged" : ""} autoComplete="new-password" spellCheck={false}/>
          </FormGroup>
        </div>}
        {form.credentials === 'role' && <FormGroup label="Role ARN" labelFor="bucket-role-arn" helperText="Create the role with the trust policy below, attach the policy to it, then write its ARN here.">
          <InputGroup id="bucket-role-arn" value={form.role_arn} onChange={e => update({ role_arn: e.target.value })} placeholder="arn:aws:iam::123456789012:role/qaboard" className={Classes.MONOSPACE_TEXT} spellCheck={false}/>
        </FormGroup>}
        {form.credentials === 'server' && <p className={`${Classes.TEXT_MUTED} qa-note`}>
          What the server finds in its environment (its instance or pod role, <code>AWS_ACCESS_KEY_ID</code>…){server.identity && <>: <span {...mono}>{server.identity}</span></>}.
        </p>}
      </Step>

      <Step>
        <Legend number={3}>Permissions</Legend>
        {preview?.data
          ? <>
            {form.provider === 'r2' && <p style={{ margin: '0 0 8px' }}>
              In Cloudflare's dashboard, <strong>R2 → Manage API tokens → Create API token</strong>: permission <strong>{read_only(form) ? 'Object Read only' : <>Object Read &amp; Write</>}</strong>,
              applied to the bucket <code>{form.bucket.trim()}</code> only. Its access key id and secret are the credentials above.
            </p>}
            <PolicyBlock
              label={form.provider === 'r2' ? "What QA-Board does with the bucket" : form.credentials === 'role' ? "Give the role exactly this policy" : "Give these credentials exactly this policy"}
              what="the policy"
              json={preview.data.policy}
            >
              <p className={`${Classes.TEXT_MUTED} qa-note`}>
                {form.provider === 'aws'
                  ? <>In AWS's console, <strong>IAM → Policies → Create policy → JSON</strong>, then attach it to the {form.credentials === 'role' ? 'role' : form.credentials === 'server' ? "server's identity" : "access key's user"}. </>
                  : form.provider === 's3' ? <>As the policy of the access key's user, in your storage's console. </> : null}
                It only allows the files under <span {...mono}>{preview.data.url ?? where}</span>{form.delete ? '' : ', and no deletion'}.
              </p>
            </PolicyBlock>
            {preview.data.trust_policy && <PolicyBlock label="Trust policy of the role" what="the trust policy" json={preview.data.trust_policy}>
              <p className={`${Classes.TEXT_MUTED} qa-note`}>
                In <strong>IAM → Roles → the role → Trust relationships</strong>. Only this server can assume the role, and only
                with the external id <code style={{ overflowWrap: 'anywhere' }}>{preview.data.external_id}</code>, made for this bucket.
              </p>
            </PolicyBlock>}
          </>
          : <p className={`${Classes.TEXT_MUTED} qa-note`} style={{ fontSize: 13 }}>
            {preview?.error
              // e.g. "Which AWS region is the bucket in? e.g. eu-west-1."
              ?? <>The exact policy to copy in your cloud's console shows up here once the bucket{aws ? ', its region' : ''} are filled.</>}
          </p>}
      </Step>

      <Button variant="minimal" size="small" icon={advanced ? 'chevron-down' : 'chevron-right'} text="Advanced" aria-expanded={advanced} onClick={() => setAdvanced(!advanced)} style={{ marginBottom: 8 }}/>
      {!read_only(form) && <FormGroup label="Largest file a run can keep" labelFor="bucket-max-file-size" helperText={<>Bigger files are refused, and the run says which: most are there by mistake, like core dumps. Files from 100 MiB are sent in parts; above {binary_size(standard)}, runs need a recent <code>qa</code>. You can change it at any time.</>}>
        <HTMLSelect id="bucket-max-file-size" value={form.max_file_size ?? standard} onChange={e => update({ max_file_size: Number(e.target.value) })}>
          {size_choices.map(size => <option key={size} value={size}>{binary_size(size)}{size === standard ? ' (default)' : ''}</option>)}
        </HTMLSelect>
      </FormGroup>}
      <Collapse isOpen={advanced}>
        <Step aria-label="Advanced">
          {!read_only(form) && <>
            <Switch checked={form.checksums} onChange={e => update({ checksums: e.target.checked })} label="Check uploads with SHA-256"/>
            <p className={`${Classes.TEXT_MUTED} qa-note`}>Turn it off only if the storage refuses checksums.</p>
            <Switch checked={form.delete} onChange={e => update({ delete: e.target.checked })} label={`QA-Board deletes the files of deleted ${purpose_text(form)}`}/>
            <p className={`${Classes.TEXT_MUTED} qa-note`}>When off, the policy has no <code>s3:DeleteObject</code>: the bucket's lifecycle rules decide what goes.</p>
          </>}
          <Switch checked={form.redirect_downloads} disabled={!server.redirect_min_bytes && !form.redirect_downloads} onChange={e => update({ redirect_downloads: e.target.checked })} label="Large downloads come straight from the bucket"/>
          <p className={`${Classes.TEXT_MUTED} qa-note`}>
            {server.redirect_min_bytes
              ? <>Files from {binary_size(server.redirect_min_bytes)} that people download or open in a tab go from the bucket to their browser with a link valid a few minutes, not through QA-Board: less bandwidth for the server. Turn it on only if your users' computers reach the storage. The viewers, HTML, SVG and XML files still go through QA-Board.</>
              : <>The server's administrators turned this off: every file goes through QA-Board.</>}
          </p>
          <FormGroup label="Price per TB per month" labelFor="bucket-price" labelInfo="(optional)" helperText={<>What 1000 GB cost you per month in this bucket, to show an estimate of what the project's files cost next to its quotas: QA-Board can't see your bill. List prices, for reference: about 23 USD on Amazon S3 Standard (us-east-1), 15 USD on Cloudflare R2.</>}>
            <InputGroup id="bucket-price" value={form.price_per_tb_month} onChange={e => update({ price_per_tb_month: e.target.value })} inputMode="decimal" placeholder="e.g. 23" style={{ width: 140 }}/>
          </FormGroup>
          <FormGroup label="Addressing style" labelFor="bucket-addressing">
            <HTMLSelect id="bucket-addressing" value={form.addressing} onChange={e => update({ addressing: e.target.value })} options={[
              { value: '', label: "Automatic" },
              { value: 'path', label: "Path: https://endpoint/bucket/key" },
              { value: 'virtual', label: "Virtual host: https://bucket.endpoint/key" },
            ]}/>
          </FormGroup>
        </Step>
      </Collapse>

      <div ref={result}>
        {error && <Callout intent={Intent.DANGER} role="alert" compact style={{ marginBottom: 12 }}>{error}</Callout>}
        {test && !test.ok && refused && <p role="alert" style={{ margin: '0 0 6px' }}><strong>Nothing was saved:</strong> fix the step that failed, then test again.</p>}
        <TestSteps test={test}/>
      </div>
      <p className={Classes.TEXT_MUTED} style={{ margin: 0, fontSize: 12 }}>
        The test writes a small file with a signed URL like <code>qa</code> does, reads it, lists it{form.delete ? ' and deletes it' : ''}, under <span {...mono}>{where ?? 'the folder'}.qaboard-connection-test/</span>.
        {editing ? " Saving tests first." : " Connecting tests first: a bucket that doesn't work isn't saved."}
      </p>
    </DialogBody>
    <DialogFooter actions={<>
      <Button text="Cancel" onClick={() => onClose()}/>
      <Button icon="exchange" text="Test connection" loading={busy === 'test'} disabled={!complete || busy === 'save'} onClick={() => send(true)}/>
      <Button type="submit" intent={Intent.PRIMARY} text={editing ? "Save" : "Connect"} loading={busy === 'save'} disabled={!complete || busy === 'test'}/>
    </>}/>
  </form>;
};

// `open`: null, {} to connect a bucket, or the bucket to change
export const BucketDialog = ({ open, onClose, ...props }) => <Dialog
  isOpen={!!open}
  onClose={() => onClose()}
  title={open?.id != null ? `Change ${open.url}` : "Connect a bucket"}
  icon="cloud-upload"
  canOutsideClickClose={false}
  style={{ width: 'min(680px, calc(100vw - 24px))' }}
>
  {/* a new form each time it opens */}
  {open && <BucketForm bucket={open.id != null ? open : null} onClose={onClose} {...props}/>}
</Dialog>;


// ------------------------------------------------------------------
// The list
const Cards = styled.ul`
  list-style: none;
  margin: 0 0 12px;
  padding: 0;
  display: grid;
  gap: 10px;
  > li {
    padding: 12px 14px;
    border: 1px solid var(--qa-border);
    border-radius: 6px;
    min-width: 0;
  }
  .qa-bucket-head {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 10px;
  }
  .qa-bucket-url {
    font-weight: 600;
    font-size: 14px;
    overflow-wrap: anywhere;
  }
  .qa-bucket-line {
    margin: 6px 0 0;
    overflow-wrap: anywhere;
  }
  .qa-bucket-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 10px;
  }
`;

// "access key AKIA…": what identifies the credentials, never a secret
const credentials_text = bucket => bucket.credentials === 'role' ? <>role <span {...mono}>{bucket.role_arn}</span></>
  : bucket.credentials === 'server' ? "the server's own credentials"
  : <>access key <span {...mono}>{bucket.access_key_id}</span></>;

const runs_text = runs => `${runs ?? 0} run${runs === 1 ? '' : 's'}`;
// what a bucket that receives nothing new is kept for: its runs, its commits' artifacts, its exports
const kept_text = bucket => [
  ...(bucket.purposes?.includes('runs') || bucket.runs ? [runs_text(bucket.runs)] : []),
  ...(bucket.commits ? [`the artifacts of ${bucket.commits} commit${bucket.commits === 1 ? '' : 's'}`] : []),
  ...(bucket.purposes?.includes('exports') ? ['the exports there'] : []),
].join(' and ') || runs_text(0);

export const BucketUse = ({ bucket }) => bucket.enabled
  ? <>
    {!read_only(bucket) && <Tag intent={Intent.SUCCESS} minimal icon="cloud-upload">Receives new {purpose_text(bucket)}</Tag>}
    {reads_inputs(bucket) && <Tag intent={Intent.SUCCESS} minimal icon="cloud-download" style={read_only(bucket) ? undefined : { marginLeft: 4 }}>Inputs are read here</Tag>}
  </>
  : read_only(bucket) ? <Tag minimal icon="pause">Not read anymore</Tag>
  : <Tag minimal icon="eye-open">Kept to read {kept_text(bucket)}</Tag>;

// The last test: when, and what failed
export const BucketStatus = ({ status, compact = false }) => {
  if (!status) return <span className={Classes.TEXT_MUTED}>Not tested yet</span>;
  if (status.ok) return <span><Icon icon="tick-circle" intent={Intent.SUCCESS}/> {compact ? 'Works' : 'The connection works'}, tested <Time iso={status.at}/></span>;
  const failed = (status.steps ?? []).find(step => !step.ok);
  return <span>
    <Icon icon="error" intent={Intent.DANGER}/> <strong>{compact ? 'Test failed' : 'The connection test failed'}</strong> <Time iso={status.at}/>
    {failed && <>: {withCode(failed.label)}</>}
    {!compact && failed?.hint && <><br/><strong>{withCode(failed.hint)}</strong></>}
    {!compact && failed?.error && <><br/><span className={`${Classes.MONOSPACE_TEXT} ${Classes.TEXT_MUTED}`} style={{ fontSize: 12 }}>{failed.error}</span></>}
  </span>;
};

const Disconnect = ({ scope, bucket, onClose }) => {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  // what the server said when runs have files there: asks again, to disconnect anyway
  const [has_runs, setHasRuns] = useState(null);
  const close = () => {
    setHasRuns(null);
    onClose();
  };
  const disconnect = () => {
    setBusy(true);
    disconnectBucket(queryClient, scope, bucket?.id, { force: !!has_runs })
      .then(() => {
        showSuccess(`Disconnected ${bucket?.url}: its files are still in the bucket`);
        close();
      })
      .catch(error => {
        if (errorReason(error) === 'has_runs' && !has_runs) setHasRuns(errorMessage(error));
        else showError(errorMessage(error));
      })
      .finally(() => setBusy(false));
  };
  return <Alert
    isOpen={!!bucket}
    intent={Intent.DANGER}
    icon="disable"
    confirmButtonText={has_runs ? "Disconnect anyway" : "Disconnect"}
    cancelButtonText="Cancel"
    loading={busy}
    onConfirm={disconnect}
    onCancel={close}
  >
    {has_runs
      ? <>
        <p><strong>{has_runs}</strong></p>
        <p>To only stop new runs from going there, cancel and use "Stop sending new runs here".</p>
      </>
      : <p>Disconnect <span {...mono}>{bucket?.url}</span>? QA-Board forgets its credentials, and can't show the files of the runs stored there anymore.</p>}
    <p>QA-Board never deletes the bucket's files when disconnecting: they stay in your bucket.</p>
  </Alert>;
};

// `storage`: what projectStorageQuery answers for a scope. `admin`: the user is one of the server's administrators.
// `empty`: what to show without buckets.
export const BucketList = ({ storage, admin = false, empty = null }) => {
  const queryClient = useQueryClient();
  const { scope, buckets, server } = storage;
  const can_manage = storage.can_manage;
  const [open, setOpen] = useState(null);
  const [disconnecting, setDisconnecting] = useState(null);
  const [busy, setBusy] = useState(null);  // "<id>:<action>"
  const [tests, setTests] = useState({});  // the results of the tests run here, by bucket id

  const act = (bucket, action, change, done) => {
    setBusy(`${bucket.id}:${action}`);
    changeBucket(queryClient, scope, bucket.id, change)
      .then(done)
      .catch(error => showError(errorMessage(error)))
      .finally(() => setBusy(null));
  };
  const runTest = bucket => act(bucket, 'test', { test: true }, data => {
    setTests(tests => ({ ...tests, [bucket.id]: data?.test ?? null }));
    if (data?.test?.ok) showSuccess(`${bucket.url} works`);
    else showError(`The connection test of ${bucket.url} failed`);
  });
  const setEnabled = (bucket, enabled) => act(bucket, 'enabled', { enabled }, () => showSuccess(enabled
    ? (read_only(bucket) ? `QA-Board reads the inputs in ${bucket.url}` : `New ${purpose_text(bucket)} go to ${bucket.url}`)
    : (read_only(bucket) ? `QA-Board doesn't read the inputs in ${bucket.url} anymore: runs on them can't fetch them, the viewers can't show them.`
      : `New ${purpose_text(bucket)} don't go to ${bucket.url} anymore. What is there stays readable.`)));

  return <>
    {buckets.length === 0
      ? empty
      : <Cards aria-label="Buckets">
        {buckets.map(bucket => <li key={bucket.id} aria-label={bucket.url}>
          <div className="qa-bucket-head">
            <Icon icon="cloud" className={Classes.TEXT_MUTED}/>
            <span className={`${Classes.MONOSPACE_TEXT} qa-bucket-url`}>{bucket.url}</span>
            <BucketUse bucket={bucket}/>
            {bucket.enabled && bucket.runs > 0 && <span className={Classes.TEXT_MUTED}>{runs_text(bucket.runs)}</span>}
            {bucket.enabled && bucket.commits > 0 && <span className={Classes.TEXT_MUTED}>artifacts of {bucket.commits} commit{bucket.commits === 1 ? '' : 's'}</span>}
          </div>
          <p className="qa-bucket-line">For: <strong>{purpose_long_text(bucket)}</strong></p>
          <p className={`${Classes.TEXT_MUTED} qa-bucket-line`}>
            {provider_label(bucket.provider)}
            {bucket.endpoint && <> · <span {...mono}>{bucket.endpoint}</span></>}
            {bucket.region && <> · {bucket.region}</>}
            {' · '}{credentials_text(bucket)}
            {!bucket.checksums && <> · no checksums</>}
            {!bucket.delete && <> · QA-Board never deletes its files</>}
            {bucket.redirect_downloads && <> · large downloads straight from the bucket</>}
            {bucket.max_file_size != null && <> · files up to {binary_size(bucket.max_file_size)}</>}
          </p>
          <p className="qa-bucket-line">
            <BucketStatus status={bucket.status}/>
          </p>
          {tests[bucket.id] && !tests[bucket.id].ok && <div style={{ marginTop: 8 }}><TestSteps test={tests[bucket.id]}/></div>}
          {can_manage && <div className="qa-bucket-actions">
            <Button size="small" icon="exchange" text="Test" aria-label={`Test ${bucket.url}`} loading={busy === `${bucket.id}:test`} onClick={() => runTest(bucket)}/>
            <Button size="small" icon="edit" text="Edit" aria-label={`Edit ${bucket.url}`} onClick={() => setOpen(bucket)}/>
            {bucket.enabled
              ? <Button size="small" icon="pause" text={read_only(bucket) ? 'Stop reading inputs here' : `Stop sending new ${purpose_text(bucket)} here`} loading={busy === `${bucket.id}:enabled`} onClick={() => setEnabled(bucket, false)}/>
              : <Button size="small" icon="play" text={read_only(bucket) ? 'Read inputs here' : `Send new ${purpose_text(bucket)} here`} loading={busy === `${bucket.id}:enabled`} onClick={() => setEnabled(bucket, true)}/>}
            <Button size="small" variant="minimal" intent={Intent.DANGER} icon="disable" text="Disconnect" aria-label={`Disconnect ${bucket.url}`} onClick={() => setDisconnecting(bucket)}/>
          </div>}
        </li>)}
      </Cards>}
    {can_manage && server.policy !== 'off' && <Button
      icon="plus"
      intent={buckets.length === 0 ? Intent.PRIMARY : Intent.NONE}
      text={buckets.length === 0 ? "Connect a bucket" : "Connect another bucket"}
      onClick={() => setOpen({})}
    />}
    {can_manage && buckets.some(bucket => bucket.enabled) && <p className={Classes.TEXT_MUTED} style={{ margin: '8px 0 0', fontSize: 12 }}>
      One bucket at a time receives the new runs of {is_project_scope(scope) ? 'the project' : scope_text(scope)}, one its commits' new artifacts, and one its exports: connecting another for the same use keeps this one to read what it has.
    </p>}
    <BucketDialog open={open} onClose={() => setOpen(null)} scope={scope} server={server} admin={admin}/>
    <Disconnect scope={scope} bucket={disconnecting} onClose={() => setDisconnecting(null)}/>
  </>;
};

// The buckets of a scope, loaded: for Admin → Storage, where admins manage groups' and everyone's
export const ScopeBuckets = ({ scope, admin = false }) => {
  const { data, isPending, error, refetch } = useQuery(projectStorageQuery(scope));
  if (isPending) return <Loading label="Loading the buckets"/>;
  if (!data) return <QueryError error={error} refetch={refetch} what="the buckets"/>;
  return <BucketList storage={data} admin={admin} empty={<p className={Classes.TEXT_MUTED}>No bucket is connected for {scope_text(scope)} anymore.</p>}/>;
};
