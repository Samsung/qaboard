// Where exports go: one entry per destination, and the only place the web app tells them apart.
// - WHERE: what the export dialog offers under "Where" (plugins/ExportDialog.jsx), in this order: its label and
//   one-line help, when it's offered, its preview and how it's made, its button, what its preview says.
// - KINDS: what an export's record says once asked for (GET /api/v1/exports/<id>, Storage usage → Exports), by its
//   `destination`: its state tags, what's said while it waits, and its "done" callout.
// The server's side: backend/backend/export_destinations/ (one class per destination; `label` is the same words).
// Adding a destination: its class there, an entry in WHERE and in KINDS here.
//
// Words people read: an "export" goes somewhere; a "zip" is downloaded at once, or "prepared" by QA-Board first;
// a "link" is only the download link of a prepared zip (and the hard links of folders, "As: Links"); a "team machine"
// is where an agent (`qa agent run --export-to`) writes exports: people see its name, e.g. "lab", never "agent".
import { AnchorButton, Button, Classes, Tooltip } from "@blueprintjs/core";

import { copyWithToast } from "../utils/clipboard";
import { human_size } from "./plan";

export const plural = (n, word, words) => `${n} ${n === 1 ? word : (words ?? `${word}s`)}`;

const What = ({ p }) => <><strong>{plural(p.nb_files, 'file')}</strong>{p.nb_crops > 0 && <> ({plural(p.nb_crops, 'crop')})</>} from {plural(p.nb_runs, 'run')}</>;
const Mono = ({ children }) => <code style={{ wordBreak: 'break-all' }}>{children}</code>;
const muted = text => <span className={Classes.TEXT_MUTED}> {text}</span>;
const files_name_help = "In the new folder's name, after the date: find it later in Storage usage → Exports.";
const FolderSummary = ({ p, type }) => <p style={{ marginBottom: 6 }}>
  <What p={p}/> into {p.folder_exists ? 'the folder' : 'a new folder'} <Mono>{p.folder}</Mono>{type === 'link' ? ", as links to the runs' files." : ', as copies.'}
</p>;

// A team machine, while it can't take an export yet (`agent.state` of the preview, or of a queued export)
export const agent_waits = agent => !agent?.name ? null
  : agent.state === 'busy' ? `${agent.name} is running batches: it takes the export when one ends.`
  : agent.state === 'offline' ? `${agent.name} isn't running. If it doesn't start within 15 minutes, the export fails.`
  : agent.state === 'missing_folder' ? `${agent.name} doesn't export to ${agent.root} anymore: unless it's restarted with it within 15 minutes, the export fails.`
  : null;

// The options of "Where". `offer`: what the server calls it in /api/v1/config's exports.destinations (folder, zip, bucket,
// agent): the dialog offers it only then. `ctx`: {shared, destinations (exports.destinations), exports_bucket, targets,
// target, p (the preview, maybe of the previous settings), current (the preview is of these settings), email, type
// ("link" or "copy", for folders)}
export const WHERE = [
  {
    value: 'new',
    offer: 'folder',
    label: 'A new folder',
    help: () => "On the shared storage, ready at once.",
    available: ctx => ctx.shared && ctx.destinations.includes('folder'),
    preview_url: '/api/v1/exports/preview',
    // made in the request ("request"), downloaded by the browser at once ("download"), or made later ("later")
    flow: () => 'request',
    endpoint: () => '/api/v1/exports',
    sends_copies: false,
    icon: () => 'export',
    button: ({ p, current }) => p && current ? `Export ${plural(p.nb_files, 'file')}` : 'Export',
    Summary: FolderSummary,
    name_help: () => files_name_help,
  },
  {
    value: 'path',
    offer: 'folder',
    label: 'A folder I choose',
    help: () => 'A folder of yours on the shared storage, its Linux or Windows path: QA-Board adds the files to it.',
    available: ctx => ctx.shared && ctx.destinations.includes('folder'),
    preview_url: '/api/v1/exports/preview',
    flow: () => 'request',
    endpoint: () => '/api/v1/exports',
    sends_copies: false,
    icon: () => 'export',
    button: ({ p, current }) => p && current ? `Export ${plural(p.nb_files, 'file')}` : 'Export',
    Summary: FolderSummary,
    name_help: () => null,
  },
  {
    value: 'zip',
    offer: 'zip',
    label: 'A zip to download',
    help: ({ p }) => p?.archive?.available === false || !p?.archive
      ? `Your browser downloads it${p?.limit?.max ? `, up to ${human_size(p.limit.max)}` : ''}.`
      : `Your browser downloads it. ${p.archive.from > 0 ? `Over ${human_size(p.archive.from)}, QA-Board` : 'QA-Board'} prepares the zip first, then ${p.email ? 'emails you' : 'gives you'} a download link.`,
    available: ctx => ctx.destinations.includes('zip'),
    preview_url: '/api/v1/exports/zip/preview',
    // big zips are prepared (backend export_jobs.delivery): the preview says so
    flow: p => p?.delivery === 'archive' ? 'later' : 'download',
    endpoint: p => p?.delivery === 'archive' ? '/api/v1/exports/archive' : '/api/v1/exports/zip',
    sends_copies: true,
    // stays the same while the preview of new settings loads (`p` is the previous one's)
    icon: ({ p, email }) => p?.delivery === 'archive' ? (email ? 'envelope' : 'compressed') : 'download',
    button: ({ p, current, email }) => p?.delivery === 'archive'
      ? (email ? 'Prepare the zip and email me a link' : 'Prepare the zip')
      : p && current ? `Download ${plural(p.nb_files, 'file')} as a zip` : 'Download a zip',
    Summary: ({ p, email }) => <p style={{ marginBottom: 6 }}>
      <What p={p}/> in a zip{p.limit && <> of about {human_size(p.limit.bytes)}{p.nb_crops > 0 && ', plus the crops'}</>}
      {p.filename && <>, <Mono>{p.filename}</Mono></>}.
      {p.limit && !p.limit.error && (p.delivery === 'archive'
        ? muted(`It's big: QA-Board prepares it, then ${email ? 'emails you a download link' : 'lists it in Storage usage → Exports, to download'}${p.archive?.days ? `. It keeps it ${plural(p.archive.days, 'day')}` : ''}.`)
        : muted(`QA-Board sends up to ${human_size(p.limit.max)} per download.`))}
    </p>,
    name_help: ({ p, current }) => p?.delivery === 'archive'
      ? <>In the zip's name{p.filename && current ? <>: <Mono>{p.filename}</Mono></> : ''}. Find it later in Storage usage → Exports.</>
      : <>In the zip's name. Your browser downloads it as {p?.filename && current ? <Mono>{p.filename}</Mono> : 'a zip'}.</>,
  },
  {
    value: 'bucket',
    offer: 'bucket',
    label: "The project's bucket",
    help: ({ exports_bucket }) => <>QA-Board writes the files in <Mono>{exports_bucket}</Mono>, with no size limit. You download them with your own access to the bucket.</>,
    available: ctx => ctx.destinations.includes('bucket') && !!ctx.exports_bucket,
    preview_url: '/api/v1/exports/bucket/preview',
    flow: () => 'later',
    endpoint: () => '/api/v1/exports/bucket',
    sends_copies: true,
    icon: () => 'cloud-upload',
    button: ({ p, current }) => p && current ? `Export ${plural(p.nb_files, 'file')} to the bucket` : 'Export to the bucket',
    Summary: ({ p, email }) => <p style={{ marginBottom: 6 }}>
      <What p={p}/> into a new folder of <Mono>{p.where}</Mono>{p.limit && <>, about {human_size(p.limit.bytes)}{p.nb_crops > 0 && ' plus the crops'}</>}.
      {muted(`QA-Board writes them in the background, then ${email ? 'emails you' : 'lists them in Storage usage → Exports'}.`)}
      {' '}You need read access to this bucket to download them: ask the project's owners if you don't have it.
    </p>,
    name_help: ({ exports_bucket }) => <>In the new folder's name in <Mono>{exports_bucket}</Mono>, after the date: find it later in Storage usage → Exports.</>,
  },
  {
    value: 'agent',
    offer: 'agent',
    label: 'A team machine',
    help: ({ targets }) => {
      const names = [...new Set((targets ?? []).map(t => t.name))];
      return `${names.length === 1 ? names[0] : 'A machine of your team'} copies the files into a new folder there, with no size limit.`;
    },
    available: ctx => ctx.destinations.includes('agent') && ctx.targets?.length > 0,
    preview_url: '/api/v1/exports/agent/preview',
    flow: () => 'later',
    endpoint: () => '/api/v1/exports/agent',
    sends_copies: true,
    icon: () => 'desktop',
    button: ({ p, current, target }) => p && current ? `Export ${plural(p.nb_files, 'file')} to ${target.name}` : `Export to ${target.name}`,
    // "into a new folder in results on lab: alice/p/2026-11-05-night-abcd1234", and why it may wait
    Summary: ({ p }) => p.agent && <p style={{ marginBottom: 6 }}>
      <What p={p}/>, copied by <strong>{p.agent.name}</strong> into a new folder in <Mono>{p.agent.root}</Mono>: <Mono>{p.agent.folder}</Mono>.
      {p.agent.state === 'busy' && muted(agent_waits(p.agent))}
    </p>,
    name_help: () => files_name_help,
  },
];

export const where_of = value => WHERE.find(w => w.value === value);

// What the preview's refusal is titled: the destination can't take the export now (backend: Destination.refusal)
export const refusal_title = p => p.agent?.name
  ? (p.agent.state === 'offline' ? `${p.agent.name} isn't running` : `${p.agent.name} can't take it`)
  : "Can't export there now";


// --- records: what an export says once asked for ---

// Zips: Download. Exports in the project's bucket: copy their s3:// URL, or open the folder in the console
export const DownloadButton = ({ item, ...props }) => item?.download_url
  ? <AnchorButton icon="download" intent="primary" text="Download" href={item.download_url} download={item.filename} {...props}/>
  : item?.bucket_url
  ? <>
    <Tooltip content={<>Copy <code>{item.bucket_url}</code></>} hoverOpenDelay={300}>
      <Button icon="duplicate" aria-label={`Copy ${item.bucket_url}`} onClick={() => copyWithToast(item.bucket_url, { what: 'the URL' })} {...props}/>
    </Tooltip>
    {item.console_url && <Tooltip content="Open the folder in the AWS console" hoverOpenDelay={300}>
      <AnchorButton icon="share" aria-label="Open in the AWS console" href={item.console_url} target="_blank" rel="noopener noreferrer" {...props}/>
    </Tooltip>}
  </>
  : null;

// Exports in the project's bucket, once done: where, and how to get them
export const BucketFolder = ({ item }) => <>
  <p style={{ margin: '0 0 6px' }}><Mono>{item.bucket_url}</Mono></p>
  {item.sync_command && <p style={{ margin: '0 0 6px' }}>
    Get them with the AWS CLI: <Mono>{item.sync_command}</Mono>{' '}
    <Button variant="minimal" size="small" icon="duplicate" text="Copy" onClick={() => copyWithToast(item.sync_command, { what: 'the command' })}/>
  </p>}
  <p className={Classes.TEXT_MUTED} style={{ margin: '0 0 6px' }}>You need read access to the bucket: ask the project's owners if you don't have it.</p>
  <div style={{ display: 'flex', gap: 6 }}>
    <Button size="small" icon="duplicate" text="Copy the URL" onClick={() => copyWithToast(item.bucket_url, { what: 'the URL' })}/>
    {item.console_url && <AnchorButton size="small" icon="share" text="Open in the AWS console" href={item.console_url} target="_blank" rel="noopener noreferrer"/>}
  </div>
</>;

// Where an export on a team machine is: its path there once written, else "<root>/<folder> on <machine>"
export const MachinePath = ({ item }) => <Mono>{item.agent_path ?? item.where}</Mono>;

const files_of = item => plural(item.files ?? item.progress?.files ?? 0, 'file');
const size_of = item => item.bytes ? ` (${human_size(item.bytes)})` : '';
const machine_of = item => item.agent?.name ?? 'the team machine';

// `tags`: the state tags' labels that differ from the default ones. `waiting`: said while it's queued. `title`: while
// it's made. `done_title` and `Done`: once done; `ready`: the end of "Your export ...", in the toast that says so. Unknown kinds (a newer server) show its `destination_label` and `where`
const KINDS = {
  folder: {
    done_title: item => `Exported: ${files_of(item)}${size_of(item)}`,
    Done: ({ item }) => <p style={{ margin: 0 }}><Mono>{item.where ?? item.path}</Mono></p>,
  },
  archive: {
    tags: { running: 'Preparing', done: 'Ready' },
    title: item => `Preparing ${item.filename ?? 'the zip'}`,
    done_title: item => `Ready: ${files_of(item)} in ${item.filename}${size_of(item)}`,
    ready: item => `is ready to download: ${item.filename}`,
    Done: ({ item }) => <>
      <DownloadButton item={item}/>
      {item.expires_at && <p style={{ margin: '6px 0 0' }} className={Classes.TEXT_MUTED}>QA-Board keeps it until {long_date(item.expires_at)}.</p>}
    </>,
  },
  bucket: {
    tags: { running: 'Writing', done: 'Ready' },
    title: () => "Exporting to the project's bucket",
    done_title: item => `In the project's bucket: ${files_of(item)}${size_of(item)}`,
    ready: item => `is in the project's bucket: ${files_of(item)}${size_of(item)}`,
    Done: BucketFolder,
  },
  agent: {
    tags: { queued: item => `Waiting for ${machine_of(item)}`, running: item => `${machine_of(item)} is writing`, done: 'Done' },
    waiting: item => agent_waits(item.agent) ?? `${machine_of(item)} takes it in a few seconds.`,
    title: item => `Exporting to ${item.agent?.root ?? item.where} on ${machine_of(item)}`,
    done_title: item => `Done: ${files_of(item)} on ${machine_of(item)}`,
    ready: item => `is on ${machine_of(item)}: ${files_of(item)}`,
    Done: ({ item }) => <p style={{ margin: 0 }}>In <MachinePath item={item}/> on {machine_of(item)}. <code>0.export.csv</code> there lists each file and where it comes from.</p>,
  },
};
const OTHER = {
  title: item => `Exporting to ${item.destination_label ?? item.destination}`,
  done_title: item => `${item.destination_label ?? 'Exported'}: ${files_of(item)}${size_of(item)}`,
  Done: ({ item }) => item.where ? <p style={{ margin: 0 }}><Mono>{item.where}</Mono></p> : null,
};

const DEFAULT_TAGS = { queued: 'Queued', running: 'Preparing', done: 'Ready', failed: 'Failed' };

export const kind_of = item => ({ tags: {}, waiting: () => 'Waiting for its turn…', title: OTHER.title, ready: () => 'is ready', ...(KINDS[item?.destination ?? 'folder'] ?? OTHER) });

// "Waiting for lab", "Preparing"...: the label of an export's state
export const state_label = item => {
  const label = kind_of(item).tags[item.state] ?? DEFAULT_TAGS[item.state] ?? item.state;
  return typeof label === 'function' ? label(item) : label;
};

// "December 18"
export const long_date = iso => new Date(iso).toLocaleDateString('en-US', { month: 'long', day: 'numeric' });
