// /group, when no project has this id but projects below it do (group/a, group/b): it lists them. People get there by
// shortening a project's URL. Only the projects they can see: the server lists no others (/api/v1/projects).
// Quiet projects come last, not folded like in Explore: people asked for this group.
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { PageShell } from "../components/PageShell";
import { LinkButton } from "../components/states";
import { HeadingLevel } from "../components/headings";
import { userQuery } from "../api/queries";
import { useProjects } from "../hooks/projects";
import { path_segment } from "../routing/selection";
import { FilterInput, NodeCard, NoMatchingProjects, PagedNodes, TreeNode } from "./ExplorePage";
import { filter_projects, is_listed } from "./tree";

// fewer fit on a screen or two
const min_to_filter = 10;

// group: its path. subprojects: the projects below it (useSubprojects)
// can_request: signed-in users can ask for access to the group, or to the project of that name if there is one
export const GroupPage = ({ group, subprojects, can_request = false }) => {
  const { data: user } = useQuery(userQuery);
  const { data: projects } = useProjects();
  const [query, setQuery] = useState('');
  const matches = useMemo(() => {
    if (!query) return [];
    const below = Object.entries(projects ?? {}).filter(([id, details]) => id.startsWith(`${group}/`) && is_listed(details));
    return filter_projects(Object.fromEntries(below), query);
  }, [projects, group, query]);

  const { nodes, quiet_nodes, nb_projects } = subprojects;
  const count = `${nb_projects} ${user?.is_logged ? '' : 'public '}project${nb_projects === 1 ? '' : 's'}`;
  const can_filter = nb_projects > min_to_filter;
  return <PageShell title={group} description={user?.is_logged ? count : `${count}. Sign in to see those shared with you.`}>
    {(can_filter || can_request) && <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px 10px', marginBottom: 12 }}>
      {can_filter && <div style={{ flex: '0 1 300px', minWidth: 0 }}><FilterInput query={query} setQuery={setQuery}/></div>}
      {can_request && <LinkButton to={`/${path_segment(group)}/access`} icon="key" text="Request access" style={{ marginLeft: 'auto' }}/>}
    </div>}
    <HeadingLevel level={2}>
      {!query && <PagedNodes nodes={[...nodes, ...quiet_nodes]} render={node => <TreeNode key={node.id} node={node}/>}/>}
      {query && matches.length === 0 && <NoMatchingProjects query={query} onClear={() => setQuery('')}/>}
      {/* a new list for each filter: it starts at its first page */}
      {query && <div key={query}><PagedNodes nodes={matches} render={node => <NodeCard key={node.id} node={node} flat/>}/></div>}
    </HeadingLevel>
  </PageShell>;
};
