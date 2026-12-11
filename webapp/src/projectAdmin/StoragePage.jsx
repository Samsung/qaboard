// /<project>/admin/storage: bring your own bucket. The project's owners connect an S3 bucket (AWS S3, Cloudflare R2,
// S3-compatible) where the files of its uploaded runs go, instead of the server's storage.
// For those who manage the project's access (its owners, and admins): the server answers 403 to the others.
import { useQuery } from "@tanstack/react-query";
import { Classes, Intent } from "@blueprintjs/core";
import styled from "styled-components";

import { Link } from "../router";
import { errorMessage } from "../api/http";
import { useSelected } from "../selection";
import { useSiteConfig, useUser, useSharedPaths, useExportDestinations } from "../hooks";
import { useAgents } from "../agents";
import { usePageTitle, join_title, project_name } from "../pageTitle";
import { Loading, QueryError, NonIdealState } from "../components/states";
import { docsUrl } from "../admin/settings/SettingRow";
import { ProjectAdminTabs, project_admin_pages } from "./ProjectAdminTabs";
import { project_audit_page } from "./api";
import { projectStorageQuery, binary_size, scope_text } from "./storage/api";
import { BucketList } from "./storage/Buckets";
import { ProjectQuotas } from "../quotas/ProjectQuotas";
import { Callout, Heading } from "../components/headings";


const DOCS = '/docs/storage/buckets';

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
  .qa-good-to-know {
    margin: 0;
    padding-left: 18px;
    max-width: 760px;
    li {
      margin-bottom: 4px;
    }
  }
`;

const mono = { className: Classes.MONOSPACE_TEXT, style: { overflowWrap: 'anywhere' } };

// The server says why, e.g. "You need the owner role on group/repo..."
const OwnersOnly = ({ project, error }) => <NonIdealState
  icon="lock"
  title="Owners only"
  description={<>
    <p>Only the project's owners see and change where its runs' files are stored. Ask an owner if you need it.</p>
    {errorMessage(error) && <p className={Classes.TEXT_MUTED}>{errorMessage(error)}</p>}
  </>}
  action={<Link to={project_admin_pages(project)[0].to}>See who has which role</Link>}
/>;

// Where the files of the project's new runs go now, its commits' new artifacts, and its exports: where the server offers
// (/api/v1/config's exports.destinations): folders where people open the server's, zips, the bucket for exports, the
// team machines of its agents (`qa agent run --export-to`)
export const EffectiveStorage = ({ storage, project }) => {
  const { effective, effective_artifacts, effective_exports } = storage;
  const shared = useSharedPaths();
  const destinations = useExportDestinations();
  const bucket_offered = destinations.includes('bucket');
  const machines = useAgents(project, { enabled: destinations.includes('agent') && !(bucket_offered && effective_exports) }).agents.some(agent => agent.export_roots?.length > 0);
  const elsewhere = [...(shared && destinations.includes('folder') ? ['export to folders'] : []), ...(destinations.includes('zip') ? ['download zips'] : []),
    ...(destinations.includes('agent') && machines ? ['export to team machines'] : [])];
  const where = (bucket, what) => bucket
    ? <><strong {...mono}>{bucket.url}</strong>
      {bucket.inherited && <>: set for {scope_text(bucket.scope)} by the server's administrators. The project can connect its own bucket, which wins</>}
    </>
    : <><strong>The QA-Board server's storage</strong>: {storage.buckets.length ? `no bucket receives new ${what}` : 'no bucket is connected'}</>;
  return <section aria-label="Where new files go">
    <Heading look={4}>Where new files go</Heading>
    <ul className="qa-good-to-know" style={{ listStyle: 'none', paddingLeft: 0 }}>
      <li>Runs' files: {where(effective, 'runs')}.</li>
      <li>Commits' artifacts (<code>qa save-artifacts</code>): {where(effective_artifacts, 'artifacts')}.</li>
      <li>Exports: {effective_exports && bucket_offered
        ? <>people can choose <strong {...mono}>{effective_exports.url}</strong>{effective_exports.inherited && <>, set for {scope_text(effective_exports.scope)} by the server's administrators</>}</>
        : <>{effective_exports
          ? <><strong {...mono}>{effective_exports.url}</strong> is for exports, but this server doesn't offer exports to buckets: its administrators turn them on in Admin → Settings → Storage (<em>Export destinations</em>). </>
          : 'no bucket for exports. '}
          People {elsewhere.length > 1 ? `${elsewhere.slice(0, -1).join(', ')} or ${elsewhere.at(-1)}` : elsewhere[0] ?? 'export nowhere'}</>}.</li>
    </ul>
  </section>;
};

// Why nothing can be connected here, or by this user
const Notes = ({ storage }) => {
  const { uploads, server, can_manage } = storage;
  return <>
    {!uploads.enabled && <Callout intent={Intent.WARNING} compact style={{ marginTop: 16, maxWidth: 760 }} title="This server doesn't accept uploaded files">
      {uploads.off_reason && <>{uploads.off_reason}. </>}
      Buckets have nothing to receive: projects whose runs save in a storage shared with the server don't use them.
    </Callout>}
    {server.policy === 'off'
      ? <Callout compact icon="disable" style={{ marginTop: 16, maxWidth: 760 }}>
        Buckets are turned off on this server (<code>QABOARD_PROJECT_BUCKETS</code>): runs' files go to its storage.
      </Callout>
      : server.policy === 'admins' && !can_manage
        ? <Callout compact icon="shield" style={{ marginTop: 16, maxWidth: 760 }}>
          On this server, only its administrators connect buckets: ask them to connect one for this project.
        </Callout>
        : !can_manage && <Callout compact icon="lock" style={{ marginTop: 16, maxWidth: 760 }}>
          Only the project's owners connect buckets.
        </Callout>}
  </>;
};

const GoodToKnow = ({ project }) => <section aria-label="Good to know">
  <Heading look={4}>Good to know</Heading>
  <ul className="qa-good-to-know">
    <li>Files go straight from the machine that runs <code>qa</code> to the bucket: its network must reach the bucket.</li>
    <li>The bucket needs no public access and no CORS settings.</li>
    <li>The bucket's own lifecycle and retention rules apply: QA-Board shows a file as missing once the bucket deleted it.</li>
    <li>Changing bucket only affects new runs: the others stay where they are.</li>
    <li>Every change here is in the project's <Link to={project_audit_page(project)}>audit log</Link>.</li>
  </ul>
</section>;

const ProjectStorage = ({ project }) => {
  const { data, isPending, error, refetch } = useQuery(projectStorageQuery(project));
  const user = useUser();
  if (isPending) return <Loading label="Loading the project's storage"/>;
  if (!data) return error?.response?.status === 403
    ? <OwnersOnly project={project} error={error}/>
    : <QueryError error={error} refetch={refetch} what="the project's storage"/>;
  return <>
    <EffectiveStorage storage={data} project={project}/>
    <Notes storage={data}/>
    <section aria-label="The project's buckets">
      <Heading look={4}>The project's buckets</Heading>
      <BucketList
        storage={data}
        admin={!!user?.is_admin}
        empty={<p className={Classes.TEXT_MUTED} style={{ margin: '0 0 12px' }}>The project has no bucket of its own.</p>}
      />
    </section>
    <GoodToKnow project={project}/>
    <ProjectQuotas project={project}/>
  </>;
};

// What the page is about, with the size under which files stay on the server once it is known
const Intro = ({ project }) => {
  const { data } = useQuery(projectStorageQuery(project));
  const { docs_root } = useSiteConfig();
  const inline_max = data ? data.effective?.inline_max ?? data.server.inline_max : null;
  return <p style={{ margin: '0 0 20px', maxWidth: 760 }}>
    Connect an S3 bucket (Amazon S3, Cloudflare R2, or any S3-compatible storage) to keep the files of the project's
    uploaded runs in your own storage. The server keeps each run's log, metrics and the list of its
    files{inline_max ? <>, and the files under <strong>{binary_size(inline_max)}</strong></> : null}; all its other files go straight
    from <code>qa</code> to the bucket with short-lived signed URLs, and the web app shows them as before.{' '}
    <a href={docsUrl(docs_root ?? '/', DOCS)} target="_blank" rel="noopener noreferrer">Bring your own bucket docs</a>
  </p>;
};

export const StoragePage = () => {
  const { project } = useSelected();
  usePageTitle(join_title('Storage', project_name(project)));
  return <Page>
    <ProjectAdminTabs project={project} current="storage"/>
    <Heading look={2} level={1} style={{ marginBottom: 4 }}>Storage</Heading>
    <p className={Classes.TEXT_MUTED} style={{ margin: '0 0 12px', maxWidth: 760, overflowWrap: 'anywhere' }}>
      Where the files of the runs of <strong>{project}</strong> are stored.
    </p>
    <Intro project={project}/>
    <ProjectStorage project={project}/>
  </Page>;
};

export default StoragePage;
