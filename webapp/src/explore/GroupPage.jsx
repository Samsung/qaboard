// /group, when no project has this id but projects below it do (group/a, group/b): their home page. People get there by
// shortening a project's URL, from Explore, or by a link to a page that only projects have, like /group/trends (`is_home`
// is false): we say so, and show the projects. Only those they can see: the server lists no others (/api/v1/projects).
// Projects with things to try or subprojects have a card as wide as the page, the others a tile: groups can have a hundred.
// Quiet projects come last, not folded like in Explore: people asked for this group.
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useLocation } from "react-router";
import { Classes, HTMLSelect, Icon } from "@blueprintjs/core";

import { Container } from "../components/layout";
import { ProjectAvatar } from "../components/avatars";
import Footer from "../components/Footer";
import { LinkButton } from "../components/states";
import { Callout, Heading, HeadingLevel } from "../components/headings";
import { userQuery } from "../api/queries";
import { usePrefetchProject } from "../hooks/commits";
import { useProjects } from "../hooks/projects";
import { useSiteConfig } from "../hooks/server";
import { loginUrl } from "../login/api";
import { Link } from "../routing/router";
import { useAppPageTitle } from "../routing/pageTitle";
import { path_segment, project_url } from "../routing/selection";
import { usePrefsStore } from "../stores/prefs";
import { plural } from "../utils/plural";
import { FilterInput, LastActivity, NoMatchingProjects, PagedNodes, PinButton, QuietTag, SiteNavbar, TreeNode } from "./ExplorePage";
import { Sparkline } from "./Sparkline";
import { FeaturedShowcases } from "./ThingsToTry";
import { showcases_of } from "./showcases";
import { description_of, filter_projects, is_listed, path_segments } from "./tree";
import styles from "./GroupPage.module.css";

// fewer fit on a screen or two
const min_to_filter = 10;

// mark_quiet: not when all the group's projects are quiet, it would say nothing
const ProjectTile = ({ node, mark_quiet }) => {
  const href = project_url(node.id);
  const description = description_of(node.project);
  const prefetch = usePrefetchProject(node.id);
  return <li className={styles.tile} data-testid="explore-node" {...prefetch}>
    <div className={styles.tileHeader}>
      <ProjectAvatar project={node.id} data={node.project.data ?? {}} href={href} size="32px"/>
      <Heading look={5} className={styles.tileName} title={node.id}><Link to={href}>{node.name}</Link></Heading>
      <PinButton project_id={node.id}/>
    </div>
    {description && <p className={`${Classes.TEXT_MUTED} ${styles.description}`} title={description}>{description}</p>}
    <div className={styles.tileFooter}>
      <span>{mark_quiet && node.quiet && <><QuietTag/> </>}<LastActivity activity={node.last_activity} className={Classes.TEXT_SMALL}/></span>
      <Sparkline activity={node.activity}/>
    </div>
  </li>;
};

const Tiles = ({ children }) => <ul className={styles.tiles}>{children}</ul>;

// "Explore / group / subgroup": the groups and projects above
const Breadcrumbs = ({ group, projects }) => <nav aria-label="Breadcrumbs" className={`${Classes.TEXT_MUTED} ${styles.breadcrumbs}`}>
  <Link to="/projects">Explore</Link>
  {path_segments(group, projects).slice(0, -1).map(({ name, path }) => <span key={path}> / <Link to={project_url(path)}>{name}</Link></span>)}
</nav>;

// group: its path. subprojects: the projects below it (useSubprojects)
// is_home: false on the pages that groups don't have, e.g. /group/trends
// can_request: signed-in users can ask for access to the group, or to the project of that name if there is one
export const GroupPage = ({ group, subprojects, is_home = true, can_request = false }) => {
  useAppPageTitle(group);
  const { pathname } = useLocation();
  const { data: user } = useQuery(userQuery);
  const { data: projects } = useProjects();
  const { showcases } = useSiteConfig();
  const favorites = usePrefsStore(state => state.favorites);
  const [query, setQuery] = useState('');
  const [sort, setSort] = useState('activity');
  const [now] = useState(() => Date.now());

  const { nb_projects, last_activity, activity } = subprojects;
  const shown = useMemo(() => {
    let nodes = [...subprojects.nodes, ...subprojects.quiet_nodes];
    if (query) {
      const below = Object.entries(projects ?? {}).filter(([id, details]) => id.startsWith(`${group}/`) && is_listed(details));
      nodes = filter_projects(Object.fromEntries(below), query, { favorites, now }).map(node => ({ ...node, name: node.id.slice(group.length + 1) }));
    }
    return sort === 'name' ? nodes.toSorted((a, b) => a.id.localeCompare(b.id)) : nodes;
  }, [subprojects, projects, group, query, sort, favorites, now]);
  const has_card = node => !node.project || node.children.length + node.quiet_children.length > 0 || showcases_of(showcases, node.id).length > 0;
  // what matches a filter is easier to scan as tiles only
  const cards = query ? [] : shown.filter(has_card);
  const tiles = query ? shown : shown.filter(node => !has_card(node));

  const can_filter = nb_projects > min_to_filter;
  return <div style={{ minHeight: '100vh', display: 'flex', flexDirection: 'column' }}>
    <SiteNavbar via="group"/>
    <Container as="main">
      <Breadcrumbs group={group} projects={projects}/>
      <div className={styles.header}>
        <div className={styles.title}>
          <Heading level={1} look={2} style={{ margin: 0, overflowWrap: 'anywhere' }}><Icon icon="folder-open" size={22} className={Classes.TEXT_MUTED} style={{ marginRight: 10, verticalAlign: 'baseline' }}/>{group}</Heading>
          {user && <p className={Classes.TEXT_MUTED} style={{ margin: '6px 0 0' }}>
            {user.is_logged
              ? plural(nb_projects, 'project')
              : <>{plural(nb_projects, 'public project')}. <Link to={loginUrl()}>Sign in</Link> to see those shared with you.</>}
          </p>}
        </div>
        <div className={styles.activity}>
          <LastActivity activity={last_activity}/>
          <Sparkline activity={activity} label="Batches with runs per day in all these projects, last 30 days"/>
          {can_request && <LinkButton to={`/${path_segment(group)}/access`} icon="key" text="Request access"/>}
        </div>
      </div>
      {!is_home && <Callout icon="info-sign" compact style={{ marginBottom: 16 }}>
        <strong>{group}</strong> is a group of projects: there's nothing at <code style={{ overflowWrap: 'anywhere' }}>{pathname}</code>. Pick a project to see its commits and trends.
      </Callout>}
      {can_filter && <div className={styles.controls}>
        <div style={{ flex: '0 1 300px', minWidth: 0 }}><FilterInput query={query} setQuery={setQuery}/></div>
        <HTMLSelect aria-label="Sort" value={sort} onChange={event => setSort(event.target.value)} options={[{ value: 'activity', label: 'Last active first' }, { value: 'name', label: 'By name' }]}/>
      </div>}
      <HeadingLevel level={2}>
        {query && shown.length === 0 && <NoMatchingProjects query={query} onClear={() => setQuery('')}/>}
        {/* new lists for each filter and order: they start at their first page */}
        {cards.length > 0 && <PagedNodes key={`cards ${sort}`} nodes={cards} render={node => <TreeNode key={node.id} node={node}>
          {node.project && <FeaturedShowcases project={node.id} where="group"/>}
        </TreeNode>}/>}
        {tiles.length > 0 && <PagedNodes key={`tiles ${sort} ${query}`} nodes={tiles} List={Tiles} render={node => <ProjectTile key={node.id} node={node} mark_quiet={subprojects.nodes.length > 0}/>}/>}
      </HeadingLevel>
    </Container>
    <Footer/>
  </div>;
};
