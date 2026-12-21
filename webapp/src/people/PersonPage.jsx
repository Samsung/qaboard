// /~alice: someone's page (docs/design/user-pages.md). Who they are, what runs now, what they ran (outside the CI
// unless asked: ?ci=1), and the projects they work on, each a link to the project page filtered on their work.
// Signed-in users only. The server filters everything to the projects the viewer reads.
import { useState } from "react";
import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useLocation } from "react-router";
import { Button, Classes, Collapse, Icon, Intent, Spinner, Switch, Tag, Tooltip } from "@blueprintjs/core";
import styled from "styled-components";

import { Link, useRouter, history } from "../router";
import { PageShell, RequireLogin } from "../components/PageShell";
import { UserAvatar } from "../components/avatars";
import { CannotShow, LinkButton } from "../components/states";
import { LoadMore } from "../components/LoadMore";
import { BatchStatus, DefaultMetric } from "../BatchList";
import { BatchRow, Empty, LoadError, Rows, Section, SkeletonRows } from "../home/parts";
import { is_running } from "../home/logic";
import { metrics_fill_defaults } from "../utils";
import { Time } from "../settings/format";
import { useAppPageTitle } from "../pageTitle";
import { personQuery, personProjectsQuery, personRunningQuery, personWorkQuery, person_project_url } from "./api";


const decode = value => {
  try { return decodeURIComponent(value ?? ''); } catch { return value ?? ''; }
};

const Header = styled.header`
  display: flex;
  flex-wrap: wrap;
  gap: 16px 20px;
  align-items: center;
  margin: 8px 0 20px;
  h1 { margin: 0; }
  .qa-person-names { flex: 1 1 260px; min-width: 0; }
  .qa-person-sub { display: flex; flex-wrap: wrap; gap: 4px 12px; align-items: center; margin-top: 4px; }
  .qa-person-links { display: flex; flex-wrap: wrap; gap: 8px; }
`;

const Columns = styled.div`
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(260px, 1fr);
  gap: 0 16px;
  align-items: start;
  @media (max-width: 860px) { grid-template-columns: minmax(0, 1fr); }
`;

const plural = (n, word, words = `${word}s`) => `${n} ${n === 1 ? word : words}`;

const PersonHeader = ({ person }) => {
  const name = person.full_name || person.user_name;
  const { profile = {}, links = {} } = person;
  const job = [profile.title, profile.department, profile.organization].filter(Boolean).join(' · ');
  const qs = new URLSearchParams({ scope: 'user', user: person.user_name });
  return <Header>
    <UserAvatar user={person} size="64px" alt=""/>
    <div className="qa-person-names">
      <h1 className={`${Classes.HEADING} qa-h2`}>{name}</h1>
      <div className={`qa-person-sub ${Classes.TEXT_MUTED}`}>
        {person.full_name && <span>@{person.user_name}</span>}
        {job && <span>{job}</span>}
        {person.is_me && <Tag minimal round>you</Tag>}
        {person.kind === 'service' && <Tag minimal round icon="build">service account{person.owner?.project ? ` of ${person.owner.project}` : ''}</Tag>}
        {person.status === 'disabled' && <Tag minimal round intent={Intent.WARNING}>disabled</Tag>}
        {!person.has_account && <Tooltip content={`Nobody signed in as ${person.user_name}: these are the runs sent with this name (QA_USER or the login on the machine that ran them), unverified.`}>
          <Tag minimal round icon="help">no account</Tag>
        </Tooltip>}
      </div>
    </div>
    <div className="qa-person-links">
      {person.is_me && <LinkButton to="/settings/profile" icon="cog" text="Your profile"/>}
      {links.activity && <LinkButton to={person.is_me ? '/activity' : `/activity?${qs}`} icon="pulse" text="Runs activity"/>}
      {links.storage && <LinkButton to={person.is_me ? '/storage' : `/storage?${qs}`} icon="database" text="Storage usage"/>}
      {links.admin && person.public_id && <LinkButton to={`/admin/users/${person.public_id}`} icon="shield" text="Manage account"/>}
    </div>
  </Header>;
};


const Running = ({ person }) => {
  const query = useQuery(personRunningQuery(person.user_name));
  const running = (query.data ?? []).filter(is_running);
  if (query.isPending || (!query.error && running.length === 0)) return null;
  return <Section id="running" title="Running now" icon={<Spinner size={14}/>}>
    {query.error
      ? <LoadError what="the running batches" error={query.error} onRetry={() => query.refetch()}/>
      : <Rows aria-label="Running batches">
        {running.map(batch => <BatchRow key={batch.id} batch={batch} icon={<Spinner size={16} intent={Intent.PRIMARY}/>}>
          <BatchStatus batch={batch}/>
        </BatchRow>)}
      </Rows>}
  </Section>;
};


// The server says how to show each batch's default metric: we don't fetch every project
const default_metric_of = batch => ({
  default_metric: batch.default_metric,
  available_metrics: batch.default_metric_info ? metrics_fill_defaults({ [batch.default_metric]: batch.default_metric_info }) : {},
});

const setCi = ci => {
  const params = new URLSearchParams(window.location.search);
  if (ci) params.set('ci', '1'); else params.delete('ci');
  const search = params.toString();
  history.replace(`${window.location.pathname}${search ? `?${search}` : ''}`);
};

const Work = ({ person, ci, ci_batches }) => {
  const query = useInfiniteQuery(personWorkQuery(person.user_name, ci));
  const batches = (query.data?.pages ?? []).flatMap(page => page.batches).filter(b => !is_running(b));
  const who = person.is_me ? 'You' : person.full_name || person.user_name;
  return <Section
    id="work"
    title={person.is_me ? "What you ran" : "What they ran"}
    icon="history"
    extra={<Tooltip content="CI pipelines' batches. Their pushes' batches are the CI's: those of service accounts." hoverOpenDelay={300}>
      <Switch
        style={{ margin: 0 }}
        checked={ci}
        onChange={event => setCi(event.target.checked)}
        label={`Include the CI${!ci && ci_batches > 0 ? ` (+${ci_batches})` : ''}`}
      />
    </Tooltip>}
  >
    {query.isPending && <SkeletonRows count={4} label="Loading the batches"/>}
    {query.error && <LoadError what="the batches" error={query.error} onRetry={() => query.refetch()}/>}
    {query.isSuccess && batches.length === 0 && <Empty>
      {ci ? `${who} ran nothing in the projects you can read.` : `${who} ran nothing outside the CI in the projects you can read.`}
    </Empty>}
    {batches.length > 0 && <Rows aria-label="Batches">
      {batches.map(batch => <BatchRow
        key={batch.id}
        batch={batch}
        icon={batch.failed_outputs > 0 ? <Icon icon="error" intent={Intent.DANGER}/> : <Icon icon="tick-circle" intent={Intent.SUCCESS}/>}
      >
        <BatchStatus batch={batch}/>
        {batch.default_metric && <DefaultMetric batch={batch} qatools_metrics={default_metric_of(batch)}/>}
      </BatchRow>)}
    </Rows>}
    {query.hasNextPage && <LoadMore onLoadMore={() => !query.isFetchingNextPage && query.fetchNextPage()} loading={query.isFetchingNextPage} loaded={batches.length} text="More batches"/>}
  </Section>;
};


const ProjectRows = ({ person, projects, label }) => <Rows aria-label={label}>
  {projects.map(row => <li key={row.project} style={{ padding: '8px 0', borderBottom: '1px solid var(--qa-border)' }}>
    <Link to={person_project_url(person.user_name, row)} style={{ fontWeight: 600, overflowWrap: 'anywhere' }}
      title={row.batches > 0 ? `${person.user_name}'s batches in ${row.project}` : `The commits ${person.user_name} wrote in ${row.project}`}>
      {row.project}
    </Link>
    <div className={`${Classes.TEXT_MUTED} ${Classes.TEXT_SMALL}`} style={{ display: 'flex', flexWrap: 'wrap', gap: '2px 10px' }}>
      {row.batches > 0 && <span>{plural(row.batches, 'batch', 'batches')}</span>}
      {row.batches === 0 && row.ci_batches > 0 && <span>{plural(row.ci_batches, 'batch', 'batches')} from the CI</span>}
      {row.commits > 0 && <span>{plural(row.commits, 'commit')}</span>}
      {row.last_activity && <Time iso={row.last_activity}/>}
    </div>
  </li>)}
</Rows>;

const Projects = ({ person, query }) => {
  const [show_ci_only, setShowCiOnly] = useState(false);
  const rows = query.data?.projects ?? [];
  const own = rows.filter(r => r.batches > 0);
  // only the CI's: their commits that it ran, batches with their token in pipelines
  const ci_only = rows.filter(r => r.batches === 0);
  const days = query.data?.days ?? 365;
  return <Section id="projects" title="Projects" icon="projects"
    extra={<span className={`${Classes.TEXT_MUTED} ${Classes.TEXT_SMALL}`}>last {days >= 365 ? `${Math.round(days / 365)} year${days >= 730 ? 's' : ''}` : `${days} days`}</span>}>
    {query.isPending && <SkeletonRows count={3} label="Loading the projects"/>}
    {query.error && <LoadError what="the projects" error={query.error} onRetry={() => query.refetch()}/>}
    {query.isSuccess && own.length === 0 && ci_only.length === 0 && <Empty>Nothing in the projects you can read.</Empty>}
    {own.length > 0 && <ProjectRows person={person} projects={own} label="Projects"/>}
    {query.isSuccess && own.length === 0 && ci_only.length > 0 && <Empty>Nothing ran outside the CI.</Empty>}
    {ci_only.length > 0 && <>
      <Button variant="minimal" size="small" icon={show_ci_only ? 'chevron-down' : 'chevron-right'} style={{ marginTop: 6 }}
        aria-expanded={show_ci_only} onClick={() => setShowCiOnly(!show_ci_only)}
        text={`${plural(ci_only.length, 'project')} only from the CI`}/>
      <Collapse isOpen={show_ci_only}><ProjectRows person={person} projects={ci_only} label="Projects only from the CI"/></Collapse>
    </>}
  </Section>;
};


const Person = ({ user_name, ci }) => {
  const query = useQuery(personQuery(user_name));
  const person = query.data;
  // after PageShell's, once we know their name
  useAppPageTitle(person ? person.full_name || person.user_name : user_name);
  const projects = useQuery({ ...personProjectsQuery(user_name), enabled: !!person });
  if (query.isPending)
    return <SkeletonRows count={3} label="Loading"/>;
  if (query.error)
    return <CannotShow error={query.error} kind="person" name={user_name} refetch={query.refetch}
      hint="Nobody has this user name, or they ran nothing in the projects you can read."/>;
  const ci_batches = (projects.data?.projects ?? []).reduce((total, row) => total + row.ci_batches, 0);
  return <>
    <PersonHeader person={person}/>
    <Columns>
      <div>
        <Running person={person}/>
        <Work person={person} ci={ci} ci_batches={ci_batches}/>
      </div>
      <Projects person={person} query={projects}/>
    </Columns>
  </>;
};


export const PersonPage = () => {
  const { match } = useRouter();
  const location = useLocation();
  const user_name = decode(match?.params?.user_name).trim();
  const ci = new URLSearchParams(location.search).get('ci') === '1';
  return <PageShell wide>
    <RequireLogin what="see people's pages">
      {() => <Person key={user_name} user_name={user_name} ci={ci}/>}
    </RequireLogin>
  </PageShell>;
};

export default PersonPage;
