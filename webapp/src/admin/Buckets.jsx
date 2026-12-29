// Admin → Storage → Buckets: every bucket connected on the server (backend/api/project_storage.py). Projects' owners
// connect theirs from the project's Admin → Storage page; admins connect buckets for a group ("team-a/") or for
// every project ("*") here.
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, Classes, Dialog, DialogBody, HTMLTable } from "@blueprintjs/core";

import { Link } from "../routing/router";
import { path_segment } from "../routing/selection";
import { useSiteConfig } from "../hooks/server";
import { Loading } from "../components/states";
import { AdminError } from "./states";
import { docsUrl } from "./settings/SettingRow";
import { adminBucketsQuery, is_project_scope, scope_text } from "../projectAdmin/storage/api";
import { BucketDialog, BucketStatus, BucketUse, ScopeBuckets } from "../projectAdmin/storage/Buckets";
import { Heading } from "../components/headings";


const DOCS = '/docs/storage/buckets';
const mono = { className: Classes.MONOSPACE_TEXT, style: { overflowWrap: 'anywhere' } };

const policy_text = {
  owners: "Projects' owners connect their own from the project's Admin → Storage page.",
  admins: <>Only admins connect buckets (<code>QABOARD_PROJECT_BUCKETS=admins</code>).</>,
  off: <>Buckets are turned off (<code>QABOARD_PROJECT_BUCKETS=off</code>).</>,
};

export const Buckets = () => {
  const { data, isPending, error, refetch } = useQuery(adminBucketsQuery);
  const { docs_root = '/' } = useSiteConfig();
  const [connecting, setConnecting] = useState(false);
  const [managing, setManaging] = useState(null);  // a group's scope or "*"
  return <section aria-labelledby="buckets-title" style={{ marginBottom: 28 }}>
    <div style={{ display: 'flex', alignItems: 'baseline', gap: 12, flexWrap: 'wrap' }}>
      <Heading look={4} id="buckets-title" style={{ margin: 0 }}>Buckets</Heading>
      <a href={docsUrl(docs_root, DOCS)} target="_blank" rel="noopener noreferrer" style={{ marginLeft: 'auto', fontSize: 13 }}>Docs</a>
    </div>
    <p className={Classes.TEXT_MUTED} style={{ margin: '6px 0 12px', maxWidth: 760 }}>
      S3 buckets that receive the files of uploaded runs, straight from <code>qa</code>, instead of the server's storage.{' '}
      {data && policy_text[data.server.policy]}
      {data && <> S3-compatible storages allowed (<code>QABOARD_BUCKET_ENDPOINTS</code>): {data.server.endpoints.length
        ? <span {...mono}>{data.server.endpoints.join(' ')}</span>
        : 'none, only Amazon S3'}.</>}
    </p>
    {isPending ? <Loading label="Loading the buckets"/>
      : error ? <AdminError error={error} refetch={refetch} what="the buckets"/>
      : <>
        {data.buckets.length > 0
          ? <div style={{ overflowX: 'auto' }}>
            <HTMLTable compact striped style={{ width: '100%' }} aria-label="Buckets">
              <thead><tr><th>New runs of</th><th>Bucket</th><th>Use</th><th>Runs</th><th>Last test</th><th>Actions</th></tr></thead>
              <tbody>
                {data.buckets.map(bucket => <tr key={bucket.id}>
                  <td style={{ overflowWrap: 'anywhere' }}>{is_project_scope(bucket.scope) ? bucket.scope : scope_text(bucket.scope)}</td>
                  <td {...mono}>{bucket.url}</td>
                  <td><BucketUse bucket={bucket}/></td>
                  <td>{bucket.runs ?? 0}</td>
                  <td><BucketStatus status={bucket.status} compact/></td>
                  <td style={{ whiteSpace: 'nowrap' }}>
                    {is_project_scope(bucket.scope)
                      ? <Link to={`/${path_segment(bucket.scope)}/admin/storage`} aria-label={`Storage of ${bucket.scope}`}>Project's storage</Link>
                      : <Button size="small" variant="outlined" text="Manage" aria-label={`Manage the buckets of ${scope_text(bucket.scope)}`} onClick={() => setManaging(bucket.scope)}/>}
                  </td>
                </tr>)}
              </tbody>
            </HTMLTable>
          </div>
          : <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>No bucket is connected: uploaded runs are on the server's storage.</p>}
        <Button icon="add" text="Connect a bucket for a group or all projects…" style={{ marginTop: 12 }} onClick={() => setConnecting(true)}/>
        <BucketDialog open={connecting ? {} : null} onClose={() => setConnecting(false)} scope="" scopeEditable server={data.server} admin/>
      </>}
    <Dialog
      isOpen={!!managing}
      onClose={() => setManaging(null)}
      title={managing ? `Buckets of ${scope_text(managing)}` : ''}
      icon="cloud"
      style={{ width: 'min(760px, calc(100vw - 24px))' }}
    >
      <DialogBody>{managing && <ScopeBuckets scope={managing} admin/>}</DialogBody>
    </Dialog>
  </section>;
};

export default Buckets;
