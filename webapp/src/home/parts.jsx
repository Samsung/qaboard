// The home page's building blocks: its cards, their loading and error states, and the rows of batches
import { Classes, Icon, Tag } from "@blueprintjs/core";
import styled from "styled-components";

import { Link } from "../routing/router";
import { path_segment } from "../routing/selection";
import { batch_own_name, batch_url, OriginTag } from "../commitLists/BatchList";
import { commit_branch, commit_message, shortId } from "../utils/commits";
import { Time } from "../settings/format";
import { QueryError } from "../components/states";
import { person_url } from "../people/api";


const SectionCard = styled.section`
  && { padding: 12px 16px; margin-bottom: 16px; }
  > header {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    justify-content: space-between;
    gap: 4px 12px;
    margin-bottom: 4px;
  }
  > header h2 {
    margin: 0;
    font-size: 15px;
    display: flex;
    align-items: center;
    gap: 8px;
  }
`;

// A card with a heading. `id` names it for screen readers and links
export const Section = ({ id, title, icon, extra, children, ...props }) => <SectionCard className={Classes.CARD} aria-labelledby={`home-${id}`} data-testid={`home-${id}`} {...props}>
  <header>
    <h2 id={`home-${id}`} className={Classes.HEADING}>{icon && <Icon icon={icon} className={Classes.TEXT_MUTED}/>}{title}</h2>
    {extra}
  </header>
  {children}
</SectionCard>;

// The link at the bottom of a card to the rest: the same in every card. Not in a <p>: App.css underlines links in sentences
export const MoreLink = styled.div`
  margin: 10px 0 2px;
  font-size: 13px;
  a {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    text-decoration: none;
  }
  a:hover {
    text-decoration: underline;
  }
`;

export const Rows = styled.ul`
  list-style: none;
  margin: 0;
  padding: 0;
`;

export const Row = styled.li`
  display: grid;
  grid-template-columns: 20px minmax(0, 1fr) auto;
  gap: 2px 10px;
  align-items: center;
  padding: 8px 0;
  border-bottom: 1px solid var(--qa-border);
  &:last-child { border-bottom: none; }
  .qa-home-meta { display: flex; flex-wrap: wrap; gap: 2px 8px; align-items: center; font-size: 13px; min-width: 0; }
  .qa-home-title { font-weight: 600; overflow-wrap: anywhere; }
  .qa-home-title:not(:hover) { color: var(--qa-text); }
  /* one line: what's long (branches, messages) is cut, the full text on hover */
  .qa-home-sub { display: flex; gap: 8px; align-items: center; font-size: 12px; min-width: 0; overflow: hidden; white-space: nowrap; margin-top: 2px; }
  .qa-home-sub > * { flex: none; }
  .qa-home-sub > .qa-home-cut { flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
  /* the branch is cut first, the project only past 45% */
  .qa-home-sub > .qa-home-project { flex-shrink: 0; max-width: 45%; }
  .qa-home-side { display: flex; flex-wrap: wrap; gap: 4px; justify-content: flex-end; align-items: center; }
  .qa-batch-recap { display: inline-flex; flex-wrap: wrap; gap: 0 12px; font-size: 13px; font-variant-numeric: tabular-nums; }
  @media (max-width: 560px) {
    grid-template-columns: 20px minmax(0, 1fr);
    .qa-home-side { grid-column: 2; justify-content: flex-start; }
  }
`;

// Placeholder rows while a list loads: the page doesn't jump when it arrives
export const SkeletonRows = ({ count = 3, label }) => <Rows aria-busy="true" aria-label={label}>
  {Array.from({ length: count }, (_, i) => <Row key={i}>
    <span className={Classes.SKELETON} style={{ width: 16, height: 16 }}/>
    <div>
      <div className={Classes.SKELETON} style={{ width: '45%', height: 14, marginBottom: 6 }}/>
      <div className={Classes.SKELETON} style={{ width: '70%', height: 12 }}/>
    </div>
    <span className={Classes.SKELETON} style={{ width: 60, height: 18 }}/>
  </Row>)}
</Rows>;

// The cards' errors: the callout used inside pages (components/states.jsx), compact to fit a card
export const LoadError = ({ what, error, onRetry }) => <QueryError compact error={error} what={what} refetch={onRetry}/>;

export const Empty = ({ children }) => <p className={Classes.TEXT_MUTED} style={{ margin: '6px 0' }}>{children}</p>;

export const ProjectLink = ({ project }) => <Link to={`/${path_segment(project)}`} className={Classes.TEXT_MUTED} style={{ overflowWrap: 'anywhere' }}>{project}</Link>;

// A batch: its commit's message, the batch's name when it isn't the CI's `default`, then the project, branch and when
// it last ran. `icon` says how it went, `children` go on the right.
export const BatchRow = ({ batch, icon, show_user = false, link: link_, children }) => {
  const link = link_ === undefined ? batch_url(batch.project, batch) : link_;
  const { commit } = batch;
  const message = commit_message(commit).split('\n')[0];
  const branch = commit_branch(commit);
  const name = batch_own_name(batch);
  return <Row>
    {icon}
    <div style={{ minWidth: 0 }}>
      <div className="qa-home-meta">
        <Link to={link} className="qa-home-title" title={commit?.message}>{message || (commit?.id ? shortId(batch.project, commit.id) : name ?? 'default')}</Link>
        {name && <Tag minimal round title={batch.label}>{name}</Tag>}
        {batch.origin && batch.origin !== 'ci' && <OriginTag origin={batch.origin}/>}
      </div>
      <div className={`qa-home-sub ${Classes.TEXT_MUTED}`}>
        <span className="qa-home-cut qa-home-project"><ProjectLink project={batch.project}/></span>
        {branch && <span className="qa-home-cut" title={branch}><Icon icon="git-branch" size={12}/> {branch}</span>}
        {batch.latest_output_datetime && <Time iso={batch.latest_output_datetime}/>}
        {show_user && batch.user_name && <span><Icon icon="person" size={12}/> <Link to={person_url(batch.user_name)} className={Classes.TEXT_MUTED}>{batch.user_name}</Link></span>}
      </div>
    </div>
    <div className="qa-home-side">{children}</div>
  </Row>;
};
