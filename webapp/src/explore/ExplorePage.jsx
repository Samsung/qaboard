// Explore: every project, as a tree of their paths. Groups collapse, quiet projects fade (see ./tree.js).
// <ExploreList/> is the list alone, for other pages; <ExplorePage/> adds the navbar and the footer.
// A group's own page, /group: ./GroupPage.jsx.
import { Fragment, useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "../routing/router";
import styled from "styled-components";
import { project_url } from "../routing/selection";

import { DateTime } from 'luxon';

import {
  Classes,
  Colors,
  Card,
  AnchorButton,
  Button,
  Icon,
  Tag,
  Tooltip,
  Intent,
  InputGroup,
  NavbarDivider,
  NavbarGroup,
  NavbarHeading,
  Alignment,
} from "@blueprintjs/core";
import { Container } from "../components/layout";
import { ProjectAvatar } from "../components/avatars";
import { LoadMore } from "../components/LoadMore";
import AuthButton from "../components/authentication/Auth"
import { WrappingNavbar } from "../components/PageShell"
import PrivateContent from "../components/authentication/PrivateContent"
import { WhatsNewLink } from '../releaseNotes/ReleaseNotes'
import { ThemeButton } from '../components/ThemeButton'
import { PaletteButton } from '../palette/CommandPalette'
import Footer, { repository_url } from '../components/Footer'
import { usePrefetchProject } from "../hooks/commits";
import { useProjects } from "../hooks/projects";
import { useSiteConfig, useUser } from "../hooks/server";
import { usePrefsStore } from '../stores/prefs'
import { project_web_url } from "../git";
import { build_tree, description_of, filter_projects, flat_node, count_projects, is_listed, quiet_tooltip } from "./tree"
import { Sparkline } from "./Sparkline"
import { Welcome, useFeaturedProjects } from "./Welcome"
import { FeaturedShowcases } from "./ThingsToTry"
import { useAppPageTitle } from "../routing/pageTitle";
import { userQuery } from "../api/queries";
import { NewProjectButton } from "../projects/NewProjectDialog";
import { ViewError, NonIdealState } from "../components/states";
import { Heading, HeadingLevel } from "../components/headings";
import { Brand } from "../components/Brand";
import { toRelative, formatDateTime } from '../utils/dates';
import { plural } from "../utils/plural";


const activity_words = { human: 'last used', run: 'last run', commit: 'last commit' };
const activity_titles = {
  human: 'The latest batch started from the web app or a terminal',
  run: 'The latest run (only the CI ran it lately)',
  commit: 'No runs yet: the latest commit',
};

export const LastActivity = ({ activity, className }) => {
  if (!activity?.date) return null;
  const date = DateTime.fromISO(activity.date, { zone: 'utc' });
  return <span className={`${Classes.TEXT_MUTED} ${className ?? ''}`} title={`${activity_titles[activity.kind]}: ${formatDateTime(date.toLocal(), DateTime.DATETIME_MED)}`}>
    {activity_words[activity.kind]} {DateTime.now().diff(date, 'minutes').minutes < 1 ? 'just now' : toRelative(date)}
  </span>;
};

export const QuietTag = () => <Tooltip content={quiet_tooltip} placement="top">
  <Tag minimal round icon="moon" style={{ cursor: 'help' }} tabIndex={0} aria-label={`Quiet: ${quiet_tooltip}`}>quiet</Tag>
</Tooltip>;


// As tall as their skeletons. They wrap at phone width.
const card_style = { margin: '0 0 10px', display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px 12px', minHeight: 84, padding: '12px 16px' };
// what's below a node, slightly indented, with a line on its left
// (less on phones)
const children_style = { margin: '-4px 0 10px clamp(6px, 3vw, 18px)', paddingLeft: 'clamp(8px, 2vw, 12px)', borderLeft: '2px solid var(--qa-border)' };

// A node's activity and buttons. On phones they get a row of their own, under the name, the activity at its start:
// next to each other they didn't fit in a card, and the last button wrapped to a row of its own
const NodeMeta = styled.div`
  flex: 0 0 auto;
  max-width: 100%;
  margin-left: auto;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: flex-end;
  gap: 4px 8px;
  @media (max-width: 640px) {
    flex-basis: 100%;
    gap: 4px;
    > :first-child {
      margin-right: auto;
      font-size: 12px;
    }
  }
`;

export const PinButton = ({ project_id }) => {
  const is_favorite = usePrefsStore(state => !!state.favorites[project_id]);
  const toggleFavorite = usePrefsStore(state => state.toggleFavorite);
  return <Button
    variant="minimal"
    aria-label={is_favorite ? "Unpin" : "Pin"}
    title={is_favorite ? "Pinned on top of the list (only for you). Click to unpin." : "Pin on top of the list (only for you)"}
    icon={<Icon icon={is_favorite ? "star" : "star-empty"} style={{color: Colors.GOLD5}}/>}
    onClick={() => toggleFavorite(project_id)}
  />;
};

// A project, or a group of projects (`node.project` is null). `flat`: in filtered lists, with its full path.
// `children`: below, the whole width of the card (Featured's things to try)
export const NodeCard = ({ node, expanded, onToggle, flat = false, children }) => {
  const project = node.project;
  const data = project?.data || {};
  const description = description_of(project);
  const web_url = project ? project_web_url(project) : null;
  const nb_below = node.nb_projects;
  const has_below = node.children.length + node.quiet_children.length > 0;
  // a group's page lists what's below it (GroupPage.jsx)
  const href = project_url(node.id);
  const sparkline_label = nb_below ? "Batches with runs per day, last 30 days, with what's below" : undefined;
  const prefetch = usePrefetchProject(project ? node.id : null);

  return (
    <Card style={card_style} data-testid="explore-node" {...prefetch}>
      <div style={{flex: '0 0 auto'}}>
        {project
          ? <ProjectAvatar project={node.id} data={data} href={href} size="40px"/>
          : <span style={{display: 'inline-flex', width: 40, height: 40, alignItems: 'center', justifyContent: 'center'}}><Icon icon={expanded ? "folder-open" : "folder-close"} size={24} className={Classes.TEXT_MUTED}/></span>}
      </div>
      <div style={{flex: '1 1 160px', minWidth: 0}}>
        <Heading look={5} style={{margin: 0, overflowWrap: 'anywhere'}} title={node.id}>
          <Link to={href}>{node.name}</Link>
        </Heading>
        {!flat && node.name !== node.id && <div className={`${Classes.TEXT_MUTED} ${Classes.TEXT_SMALL}`} style={{overflowWrap: 'anywhere'}}>{node.id}</div>}
        {description && <p style={{margin: '4px 0 0'}} className={Classes.TEXT_MUTED}>{description}</p>}
      </div>
      {/* on its own row when it doesn't fit next to the name */}
      <NodeMeta>
        {flat && node.quiet && <QuietTag/>}
        <LastActivity activity={node.last_activity}/>
        <Sparkline activity={node.activity} label={sparkline_label}/>
        {has_below && <Button
          variant="minimal"
          size="small"
          icon={expanded ? "chevron-down" : "chevron-right"}
          text={plural(nb_below, project ? 'subproject' : 'project')}
          aria-expanded={expanded}
          onClick={onToggle}
        />}
        {project && <PinButton project_id={node.id}/>}
        {web_url && <AnchorButton href={web_url} icon="git-repo" variant="minimal" aria-label="Source" className={Classes.TEXT_MUTED} title="The project's repository on your git host"/>}
      </NodeMeta>
      {children}
    </Card>
  );
};

// We render projects progressively: sites have hundreds
const page_size = 50;

// `List`: what they are in, e.g. a grid
export const PagedNodes = ({ nodes, render, List = Fragment }) => {
  const [nb_shown, setNbShown] = useState(page_size);
  return <>
    <List>{nodes.slice(0, nb_shown).map(render)}</List>
    {nb_shown < nodes.length && <LoadMore
      onLoadMore={() => setNbShown(nb => nb + page_size)}
      loaded={nb_shown}
      text={`Show more (${nodes.length - nb_shown})`}
    />}
  </>;
};

// Groups are open, projects show their subprojects on demand. Users' choices are remembered.
// `children`: in its card, like NodeCard's
export const TreeNode = ({ node, children }) => {
  const stored = usePrefsStore(state => state.exploreGroups[node.id]);
  const setExploreGroup = usePrefsStore(state => state.setExploreGroup);
  const default_expanded = !node.project;
  const expanded = stored ?? default_expanded;
  const has_below = node.children.length + node.quiet_children.length > 0;
  return <>
    <NodeCard node={node} expanded={expanded} onToggle={() => setExploreGroup(node.id, !expanded, default_expanded)}>{children}</NodeCard>
    {/* subprojects: headings under their group's */}
    {expanded && has_below && <HeadingLevel><div style={children_style}>
      {/* users already asked to see the quiet ones */}
      {node.quiet
        ? <NodeList nodes={node.quiet_children} quiet_nodes={[]} word="subproject"/>
        : <NodeList nodes={node.children} quiet_nodes={node.quiet_children} word="subproject"/>}
    </div></HeadingLevel>}
  </>;
};

const NodeList = ({ nodes, quiet_nodes, word }) => {
  // when all are quiet, folding them would leave nothing to see
  const [show_quiet, setShowQuiet] = useState(nodes.length === 0);
  const nb_quiet = count_projects(quiet_nodes);
  return <>
    <PagedNodes nodes={nodes} render={node => <TreeNode key={node.id} node={node}/>}/>
    {quiet_nodes.length > 0 && <div style={{margin: '0 0 10px'}}>
      <Tooltip content={quiet_tooltip} placement="right" openOnTargetFocus={false}>
        <Button
          variant="minimal"
          icon={show_quiet ? "chevron-down" : "moon"}
          text={`${plural(nb_quiet, `quiet ${word}`)}`}
          aria-expanded={show_quiet}
          className={Classes.TEXT_MUTED}
          onClick={() => setShowQuiet(shown => !shown)}
        />
      </Tooltip>
      {show_quiet && <div style={{...children_style, marginTop: 6}}>
        <PagedNodes nodes={quiet_nodes} render={node => <TreeNode key={node.id} node={node}/>}/>
      </div>}
    </div>}
  </>;
};


// Every way results get to the server: projects appear with their first ones
const ways_to_send = [
  { code: 'qa batch', text: 'runs your code on your inputs', doc: 'docs/running-your-code' },
  { code: 'qa upload', text: 'saves files your tools wrote: test reports, benchmarks...', doc: 'docs/upload-results' },
  { code: 'qaboard.start_run()', text: 'logs from Python code: a training, a notebook', doc: 'docs/log-from-code' },
];

const EmptyList = styled.ul`
  list-style: none;
  margin: 12px auto;
  padding: 0;
  max-width: 420px;
  text-align: left;
  li { display: flex; flex-direction: column; gap: 2px; padding: 8px 0; border-top: 1px solid var(--qa-border); }
  li:first-child { border-top: none; }
  a code { white-space: nowrap; }
`;

const EmptyProjects = ({ docs_root, support_url }) => <div style={{margin: '8vh 0 24px'}}>
  <NonIdealState
    icon="heatmap"
    title="No projects yet"
    description={<div>
      <p style={{margin: 0}}>A project shows here when it sends its first results:</p>
      <EmptyList>
        {ways_to_send.map(way => <li key={way.code}>
          <a href={`${docs_root}${way.doc}`}><code>{way.code}</code></a>
          <span className={Classes.TEXT_MUTED}>{way.text}</span>
        </li>)}
      </EmptyList>
      <p style={{margin: 0}}>
        New to QA-Board? See <a href={`${docs_root}docs/get-started/overview`}>where to start</a>
        {support_url && <>, and <a href={support_url}>ask the maintainers</a> if you run into issues</>}.
      </p>
    </div>}
  />
</div>;

export const NoMatchingProjects = ({ query, onClear }) => <div style={{marginTop: '10vh'}}>
  <NonIdealState
    icon="search"
    title="No matching projects"
    description={<p>No project's name or description matches <strong>{query}</strong>.</p>}
    action={<Button icon="cross" text="Clear the filter" onClick={onClear}/>}
  />
</div>;

export const FilterInput = ({ query, setQuery }) => <InputGroup
  intent={query ? Intent.PRIMARY : undefined}
  value={query}
  leftIcon="search"
  placeholder="Filter projects..."
  aria-label="Filter projects"
  rightElement={query ? <Button variant="minimal" icon="cross" aria-label="Clear the filter" onClick={() => setQuery('')}/> : undefined}
  onChange={e => setQuery(e.target.value)}
/>;

// Placeholder cards while the projects load, the page doesn't jump when they arrive
const ProjectCardSkeleton = () => <Card style={card_style}>
  <div className={Classes.SKELETON} style={{width: 40, height: 40, borderRadius: '50%', flex: 'none'}}/>
  <div style={{flex: 1}}>
    <div className={`${Classes.HEADING} qa-h5 ${Classes.SKELETON}`} style={{width: '30%'}}>project</div>
    <p className={Classes.SKELETON} style={{width: '60%', marginBottom: 0}}>description</p>
  </div>
  <div className={Classes.SKELETON} style={{width: 160, height: 24}}/>
</Card>;


// `level`: of its title, "Explore": the page's (1), else 2 under the welcome's h1
export const ExploreList = ({ level = 1 }) => {
  const { data: projects = {}, error, isPending, refetch } = useProjects();
  const { docs_root, support_url } = useSiteConfig();
  const favorites = usePrefsStore(state => state.favorites);
  const [query, setQuery] = useState('');
  // the same "now" while the page is open: what's quiet doesn't change under users' eyes
  const [now] = useState(() => Date.now());

  const listed = useMemo(() => Object.fromEntries(Object.entries(projects).filter(([, details]) => is_listed(details))), [projects]);
  const tree = useMemo(() => build_tree(listed, { favorites, now }), [listed, favorites, now]);
  const matches = useMemo(() => query ? filter_projects(listed, query, { favorites, now }) : [], [listed, query, favorites, now]);
  const nb_projects = Object.keys(listed).length;
  // admins chose them: never marked quiet
  const featured_ids = useFeaturedProjects();
  const featured = useMemo(() => featured_ids.filter(id => listed[id]).map(id => ({ ...flat_node(id, listed[id], { favorites, now }), quiet: false })), [featured_ids, listed, favorites, now]);

  // When a refresh fails, we keep showing the projects we have
  const failed = !!error && Object.keys(projects).length === 0;
  let warnings;
  if (failed)
    warnings = <ViewError error={error} refetch={refetch} what="the projects"/>;
  if (isPending)
    warnings = <div aria-busy="true" aria-label="Loading projects">{[0, 1, 2, 3, 4].map(i => <ProjectCardSkeleton key={i}/>)}</div>;

  let content = null;
  if (!isPending && !failed) {
    if (nb_projects === 0)
      content = <EmptyProjects docs_root={docs_root} support_url={support_url}/>;
    else if (query)
      content = matches.length === 0
        ? <NoMatchingProjects query={query} onClear={() => setQuery('')}/>
        // a new list for each filter: it starts at its first page
        : <div key={query}><PagedNodes nodes={matches} render={node => <NodeCard key={node.id} node={node} flat/>}/></div>;
    else
      content = <NodeList nodes={tree.nodes} quiet_nodes={tree.quiet_nodes} word="project"/>;
  }

  const nb_shown = query ? matches.length : nb_projects;
  return <>
    {featured.length > 0 && !query && <section id="featured" aria-labelledby="featured-title" style={{scrollMarginTop: 60}}>
      <Heading level={2} id="featured-title" style={{margin: '30px 0 12px'}}><Icon icon="star" color={Colors.GOLD5} style={{marginRight: 8, verticalAlign: 'baseline'}}/>Featured</Heading>
      <HeadingLevel level={3}>{featured.map(node => <NodeCard key={node.id} node={node} flat><FeaturedShowcases project={node.id}/></NodeCard>)}</HeadingLevel>
    </section>}
    <Heading level={level} look={2} style={{margin: '30px 0 12px'}}>Explore</Heading>
    <div style={{display: "flex", flexWrap: 'wrap', gap: '8px 10px', justifyContent: "space-between", alignItems: "center", marginBottom: '12px'}}>
      <div style={{flex: '0 1 300px', minWidth: 0}}>
        <FilterInput query={query} setQuery={setQuery}/>
      </div>
      <div style={{display: 'flex', gap: 10, alignItems: 'center', marginLeft: 'auto'}}>
        {!isPending && !failed && <Tag intent={query ? Intent.PRIMARY : undefined} minimal>{nb_shown} {query ? 'filtered ' : ''}project{nb_shown === 1 ? '' : 's'}</Tag>}
        <NewProjectButton size="small"/>
      </div>
    </div>
    <HeadingLevel level={level + 1}>
      {warnings}
      {content}
    </HeadingLevel>
  </>;
};


// Not in a fragment: Blueprint gives icons a className
const github_cat = <svg xmlns="http://www.w3.org/2000/svg" width="20" height="20" viewBox="0 0 24 24" fill="#fff" aria-hidden="true">
    <path d="M12 0c-6.626 0-12 5.373-12 12 0 5.302 3.438 9.8 8.207 11.387.599.111.793-.261.793-.577v-2.234c-3.338.726-4.033-1.416-4.033-1.416-.546-1.387-1.333-1.756-1.333-1.756-1.089-.745.083-.729.083-.729 1.205.084 1.839 1.237 1.839 1.237 1.07 1.834 2.807 1.304 3.492.997.107-.775.418-1.305.762-1.604-2.665-.305-5.467-1.334-5.467-5.931 0-1.311.469-2.381 1.236-3.221-.124-.303-.535-1.524.117-3.176 0 0 1.008-.322 3.301 1.23.957-.266 1.983-.399 3.003-.404 1.02.005 2.047.138 3.006.404 2.291-1.552 3.297-1.23 3.297-1.23.653 1.653.242 2.874.118 3.176.77.84 1.235 1.911 1.235 3.221 0 4.609-2.807 5.624-5.479 5.921.43.372.823 1.102.823 2.222v3.293c0 .319.192.694.801.576 4.765-1.589 8.199-6.086 8.199-11.386 0-6.627-5.373-12-12-12z"/>
  </svg>

// A link of the bar, that looks like a minimal button. On phones only its icon shows: the bar fits on one row
const nav_link_style = { color: '#fff' };
const NavLink = ({ icon, label, title, to, href, style, className }) => {
  const content = <>{typeof icon === 'string' ? <Icon icon={icon} color="#fff"/> : icon}<span className={`${Classes.BUTTON_TEXT} qa-nav-label`}>{label}</span></>;
  const props = { className: `${Classes.BUTTON} ${Classes.MINIMAL} ${className ?? ''}`, style: { ...nav_link_style, ...style }, title: title ?? label };
  return to ? <Link to={to} {...props}>{content}</Link> : <a href={href} {...props}>{content}</a>;
};

const SiteBar = styled(WrappingNavbar)`
  @media (max-width: 640px) {
    && { padding: 0 8px 0 12px; column-gap: 4px; }
    /* icons only: their buttons as narrow as the icons' room, so that signed out, with "Sign in", it's one row too */
    && .${Classes.NAVBAR_GROUP} > .${Classes.BUTTON}, && .${Classes.NAVBAR_GROUP} a > .${Classes.BUTTON} { padding: 0 5px; }
    /* still the links' names */
    .qa-nav-label { position: absolute; width: 1px; height: 1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
    && .${Classes.NAVBAR_DIVIDER} { display: none; }
    && .${Classes.NAVBAR_HEADING} { margin-right: 8px; }
    /* in the account's menu too; the avatar is the account */
    .qa-nav-phone-hidden, .user-display, .chevron-icon { display: none; }
  }
  /* the narrowest phones: the footer links to GitHub too */
  @media (max-width: 380px) {
    .qa-nav-github { display: none; }
  }
`;

// The bar of the pages about every project: Explore, and the home page
export const SiteNavbar = ({ via = "projects-list" }) => {
  const user = useUser();
  const { docs_root } = useSiteConfig();
  return <SiteBar className={Classes.DARK}>
      <NavbarGroup align={Alignment.LEFT}>
          <NavbarHeading><Link to="/" style={{color: '#fff', fontWeight: 'bold'}}><Brand/></Link></NavbarHeading>
          <NavbarDivider />
          {user.is_logged && <NavLink to="/projects" icon="projects" label="Explore" title="Every project"/>}
          <NavLink href={repository_url} icon={github_cat} label="GitHub" className="qa-nav-github"/>
          <NavLink href={`${docs_root}docs/user-guide/overview`} icon="help" label="User guide"/>
          <WhatsNewLink via={via}>
            <span className={`${Classes.BUTTON} ${Classes.MINIMAL}`} style={nav_link_style} title="What's new">
              <Icon icon="clean" color="#fff"/><span className={`${Classes.BUTTON_TEXT} qa-nav-label`}>What's new</span>
            </span>
          </WhatsNewLink>
      </NavbarGroup>
      <NavbarGroup align={Alignment.RIGHT}>
        <PaletteButton dark/>
        <ThemeButton style={{margin: '0 6px'}}/>
        {user.is_logged && <NavLink to="/storage" icon="database" label="Storage usage" className="qa-nav-phone-hidden" title="How much storage your runs use, and deleting what you don't need" style={{marginRight: 6}}/>}
        <AuthButton/>
      </NavbarGroup>
  </SiteBar>;
};

const ExplorePage = () => {
  useAppPageTitle('Explore');
  // signed-out visitors get the welcome admins wrote, once we know who they are (no flash for signed-in users)
  const { data: user, isPending } = useQuery(userQuery);
  const { welcome } = useSiteConfig();
  // the page's h1: the welcome's title if it shows, else Explore
  const shows_welcome = !isPending && !user?.is_logged && !!(welcome?.title || welcome?.text);
  return (
    <div style={{minHeight: '100vh', display: 'flex', flexDirection: 'column'}}>
      <SiteNavbar/>
      <Container as="main">
        {!isPending && !user?.is_logged && <Welcome/>}
        <PrivateContent>
          <ExploreList level={shows_welcome ? 2 : 1}/>
        </PrivateContent>
      </Container>
      <Footer/>
    </div>
  );
}

export default ExplorePage;
