// Admin → Security: the security-relevant settings, what this server has and what we recommend for servers that people
// we don't know can reach (open to sign-up, on the internet), from backend/security_review.py. The defaults suit
// trusted teams: these are recommendations. "Apply" saves the recommended value with the settings' endpoint (audited),
// after a confirmation; not for what the environment sets, secrets, or values without one recommendation.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Alert, Button, Classes, HTMLTable, Icon, Intent, Tag } from "@blueprintjs/core";
import styled from "styled-components";

import { Link } from "../router";
import { useSiteConfig } from "../hooks";
import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { Loading } from "../components/states";
import { AdminError } from "./states";
import { Detail } from "./Overview";
import { mailtoUrl } from "./Maintainers";
import { SourceTag } from "./settings/Provenance";
import { settingsUrl } from "./settings/model";
import { formatSettingValue } from "./settingValue";
import { docsUrl } from "./settings/SettingRow";
import { saveSetting, securityReviewQuery } from "./api";
import { AdminTabs, useAdminTab } from "./AdminTabs";
import { Callout } from "../components/headings";


const DOCS = '/docs/backend-admin/security';

export const severities = {
  high: { label: 'High', intent: Intent.DANGER, order: 0 },
  medium: { label: 'Medium', intent: Intent.WARNING, order: 1 },
  low: { label: 'Low', intent: Intent.PRIMARY, order: 2 },
};

// what to review first: highest severity, then those that couldn't be checked, then what is fine
const rank = check => check.ok === false ? severities[check.severity]?.order ?? 3 : check.ok === null || check.error ? 4 : 5;
export const sortChecks = checks => [...checks].sort((a, b) => rank(a) - rank(b));

const Table = styled(HTMLTable)`
  width: 100%;
  td { vertical-align: top; }
  .key { display: block; font-size: 12px; overflow-wrap: anywhere; }
  .recommended { max-width: 26ch; }
  .why { min-width: 36ch; max-width: 70ch; }
  .note { display: block; margin-top: 4px; }
  .status { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; }
`;

const NotSet = ({ text = 'Not set' }) => <span className={Classes.TEXT_MUTED}>{text}</span>;

export const Value = ({ value }) => {
  if (value === null || value === undefined || value === '') return <NotSet/>;
  if (Array.isArray(value) && !value.length) return <NotSet text="None"/>;
  if (typeof value === 'boolean') return <span>{value ? 'On' : 'Off'}</span>;
  if (typeof value === 'number' && value === 0) return <span>0 <span className={Classes.TEXT_MUTED}>(no limit)</span></span>;
  return <code className={Classes.CODE} style={{ overflowWrap: 'anywhere' }}>{formatSettingValue(value)}</code>;
};

// The setting in Admin → Settings, or what the server's environment sets
const Name = ({ check }) => {
  if (check.kind === 'setting' && !check.edited_in)
    return <><Link to={settingsUrl({ setting: check.key })}>{check.label}</Link><code className={`key ${Classes.TEXT_MUTED}`}>{check.key}</code></>;
  return <>{check.label}<code className={`key ${Classes.TEXT_MUTED}`}>{check.key}</code></>;
};

const Current = ({ check }) => <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 4 }}>
  <Value value={check.current}/>
  {check.kind === 'setting' && <SourceTag setting={check}/>}
  {check.source === 'env' && check.env && <span className={Classes.TEXT_MUTED} style={{ fontSize: 12 }}>Set by <code>{check.env}</code></span>}
</div>;

const Status = ({ check, onApply }) => {
  if (check.error || check.ok === null)
    return <Tag minimal icon="help" title={check.error ?? undefined}>Couldn't check</Tag>;
  if (check.ok)
    return <Tag minimal intent={Intent.SUCCESS} icon="tick">{check.not_needed ? 'Not needed' : 'OK'}</Tag>;
  const severity = severities[check.severity] ?? severities.low;
  return <div className="status">
    <Tag minimal intent={severity.intent} icon="warning-sign">To review · {severity.label}</Tag>
    {check.can_apply && <Button size="small" icon="shield" onClick={() => onApply(check)} aria-label={`Apply the recommended value of ${check.key}`} text="Apply"/>}
  </div>;
};


const ApplyAlert = ({ check, onClose }) => {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  // null while it's closed
  const key = check?.key;
  const recommended = check?.recommended;
  const apply = () => {
    setBusy(true);
    saveSetting(queryClient, key, recommended)
      .then(() => {
        toaster.show({ message: `Saved ${key}`, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });
        queryClient.invalidateQueries({ queryKey: securityReviewQuery.queryKey });
        onClose();
      })
      .catch(error => toaster.show({ message: `Could not save ${key}: ${errorMessage(error)}`, intent: Intent.DANGER, timeout: 8000 }))
      .finally(() => setBusy(false));
  };
  return <Alert
    isOpen={!!check}
    intent={Intent.PRIMARY}
    icon="shield"
    confirmButtonText="Apply"
    cancelButtonText="Cancel"
    loading={busy}
    onConfirm={apply}
    onCancel={() => onClose()}
  >
    {check && <>
      <p>Set <strong>{check.label}</strong> (<code>{check.key}</code>) to <Value value={check.recommended}/>?</p>
      <p className={Classes.TEXT_MUTED}>{check.why}</p>
      <p>It's saved as from Admin → Settings, where you can change it back, and the audit log records it.</p>
    </>}
  </Alert>;
};


const Intro = ({ maintainers }) => {
  const { docs_root = '/' } = useSiteConfig();
  return <Callout intent={Intent.PRIMARY} icon="shield" style={{ maxWidth: 900, marginBottom: 20 }} title="Recommendations for exposed servers">
    <p>
      QA-Board's defaults suit trusted teams: everyone signed in sees the projects, sends results and acts on runs.
      If people you don't know can reach this server, because anyone can sign up or because it's on the internet,
      these are the settings we recommend for it. A server for one team can keep its defaults.
    </p>
    <p style={{ margin: 0 }}>
      <a href={docsUrl(docs_root, DOCS)} target="_blank" rel="noopener noreferrer">Why each matters, and what to do around the server</a>
      {maintainers?.email && <>
        {' · '}Want a hand? QA-Board's maintainers would love to help you set it up:{' '}
        <a href={mailtoUrl(maintainers)}>write to them</a>.
      </>}
    </p>
  </Callout>;
};


// Users' files are served from this server's address (backend/security_review.py `files_host`): what QA-Board does
// meanwhile, and what admins can do. Only where it's to review: servers where people you don't know upload files, or
// whose host for users' files (QABOARD_FILES_URL) shares QA-Board's domain
const UsersFiles = ({ check }) => {
  const { docs_root = '/', report_url } = useSiteConfig();
  if (check?.ok !== false) return null;
  if (check.set) return <Callout intent={Intent.WARNING} icon="globe-network" style={{ maxWidth: 900, marginBottom: 20 }} title="People's files need hosts on another domain">
    <p>{check.note}</p>
    <p style={{ margin: 0 }}>
      <a href={docsUrl(docs_root, check.docs)} target="_blank" rel="noopener noreferrer">How to set it up</a>
    </p>
  </Callout>;
  return <Callout intent={Intent.WARNING} icon="globe-network" style={{ maxWidth: 900, marginBottom: 20 }} title="People's files are served from this server's address">
    <p>
      Whoever can send results can upload an HTML page, e.g. a fake sign-in form, and share a link to it with your
      domain. QA-Board sandboxes its scripts and, opened in a tab, shows it in a frame that says who uploaded it
      {report_url ? ', with a link to report it' : ''}. Better: give them hosts of their own, on another domain
      (QABOARD_FILES_URL).
    </p>
    {!report_url && <p>
      Set the <Link to={settingsUrl({ setting: 'web.support_url' })}>Support link</Link> to a page or an email of your
      admins: people then report such files from their frame.
    </p>}
    <p style={{ margin: 0 }}>
      <a href={docsUrl(docs_root, check.docs)} target="_blank" rel="noopener noreferrer">How to set it up</a>
    </p>
  </Callout>;
};


const Summary = ({ summary }) => {
  if (!summary) return null;
  if (!summary.to_review) return <Tag minimal round intent={Intent.SUCCESS} icon="tick">Everything follows the recommendations</Tag>;
  // by severity in the tabs
  return <Tag minimal round intent={Intent.WARNING}>{summary.to_review} to review</Tag>;
};


// What's to review, by severity, then what couldn't be checked (only when some couldn't), then what is fine
export const security_tabs = [
  { id: 'high', title: 'High', icon: 'error', intent: Intent.DANGER },
  { id: 'medium', title: 'Medium', icon: 'warning-sign', intent: Intent.WARNING },
  { id: 'low', title: 'Low', icon: 'info-sign', intent: Intent.PRIMARY },
  { id: 'unknown', title: 'Not checked', icon: 'help' },
  { id: 'ok', title: 'As recommended', icon: 'tick-circle' },
];
export const tabOfCheck = check => check.ok === true && !check.error ? 'ok'
  : check.ok === false && severities[check.severity] ? check.severity
  : 'unknown';
const empty_tab = {
  high: 'Nothing of high severity to review.',
  medium: 'Nothing of medium severity to review.',
  low: 'Nothing of low severity to review.',
  unknown: 'Every setting could be checked.',
  ok: 'No setting follows the recommendations yet.',
};

export const Security = () => {
  const { data, isPending, error, refetch } = useQuery(securityReviewQuery);
  const [applying, setApplying] = useState(null);
  const { docs_root = '/' } = useSiteConfig();
  const all = sortChecks(data?.checks ?? []);
  const count = id => all.filter(check => tabOfCheck(check) === id).length;
  const tabs = security_tabs
    .filter(t => t.id !== 'unknown' || count('unknown') > 0)
    .map(t => ({ ...t, count: count(t.id), intent: t.id !== 'ok' && count(t.id) ? t.intent : undefined }));
  const tab = useAdminTab(tabs);
  if (error) return <AdminError error={error} refetch={refetch} what="the security review"/>;
  if (isPending) return <Loading/>;
  const checks = all.filter(check => tabOfCheck(check) === tab.id);
  return <section aria-label="Security review">
    <Intro maintainers={data?.maintainers}/>
    <UsersFiles check={all.find(check => check.id === 'files_host')}/>
    <div style={{ marginBottom: 12 }}><Summary summary={data?.summary}/></div>
    <AdminTabs section="security" tabs={tabs} selected={tab} label="Security settings, by severity"/>
    {checks.length === 0 && <p className={Classes.TEXT_MUTED}>{empty_tab[tab.id]}</p>}
    {/* on narrow screens, the table scrolls sideways instead of the page */}
    {checks.length > 0 && <div style={{ overflowX: 'auto' }}>
    <Table compact aria-label="Security settings">
      <thead>
        <tr><th>Setting</th><th>Now</th><th>Recommended</th><th>Why</th><th>Status</th></tr>
      </thead>
      <tbody>
        {checks.map(check => <tr key={check.id} data-testid={`security-${check.id}`}>
          <td><Name check={check}/></td>
          <td><Current check={check}/></td>
          <td className="recommended">{check.recommended_text ?? <Value value={check.recommended}/>}</td>
          <td className="why">
            <Detail text={check.why ?? ''}/>
            {check.note && <span className="note" role="note">
              <Icon icon="warning-sign" size={12} intent={Intent.WARNING} aria-hidden/> {check.note}
            </span>}
            {check.not_needed && <span className={`note ${Classes.TEXT_MUTED}`}>{check.not_needed}</span>}
            {check.docs && <a className="note" href={docsUrl(docs_root, check.docs)} target="_blank" rel="noopener noreferrer">Docs <Icon icon="share" size={10}/></a>}
          </td>
          <td><Status check={check} onApply={setApplying}/></td>
        </tr>)}
      </tbody>
    </Table>
    </div>}
    <ApplyAlert check={applying} onClose={() => setApplying(null)}/>
  </section>;
};

export default Security;
