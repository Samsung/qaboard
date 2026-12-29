// The project's milestones in the sidebar
import { useContext, useState } from "react";
import { Colors, Icon } from "@blueprintjs/core";
import { useQueryClient } from "@tanstack/react-query";

import { useRouter } from "../routing/router";
import { path_segment } from "../routing/selection";
import { NavDisclosure, NavItem } from "./SiderNav";
import { MilestonesPanel } from "../milestones/MilestonesPanel";
import { useMilestones } from "../milestones/hooks";
import { milestone_name, milestone_path, milestone_location, milestones_of, prefetch_milestone } from "../milestones/api";
import { useComparison } from "../comparison/useComparison";
import { SiderCollapsedContext, SiderHint, NavRouterItem } from "./parts";

// Milestones: a panel to pick any of them, and the user's favorites one click away
const max_sider_favorites = 6;
export const SiderMilestones = ({ project, project_data, docs_root }) => {
  const collapsed = useContext(SiderCollapsedContext);
  const { history } = useRouter();
  const { selected } = useComparison();
  const queryClient = useQueryClient();
  const index = useMilestones(project);
  const { list, favorite_groups } = index;
  const [is_open, setOpen] = useState(false);
  // the panel can open on a favorite group: it searches for it
  const [initial_search, setInitialSearch] = useState('');
  const favorites = list.filter(m => m.is_favorite).sort((a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? ''));
  const groups = favorite_groups.filter(({ group }) => list.some(m => m.group === group || m.group?.startsWith(`${group}/`)));
  const shown = { project: selected.new_project ?? project, commit: selected.route.is_commit ? selected.new_commit_id : null, batch: selected.selected_batch_new, filter: selected.filter_batch_new };
  const current = milestones_of(index, shown);
  const select = milestone => {
    setOpen(false);
    // from qaboard.yaml: a branch, tag or commit
    if (!milestone.commit)
      return history.push(`/${path_segment(project)}/commits/${path_segment(milestone.branch)}`);
    prefetch_milestone(queryClient, milestone);
    history.push(milestone_location(milestone));
  };
  const openPanel = (search = '') => {
    setInitialSearch(search);
    setOpen(true);
  };
  const extra = { paddingLeft: 24, minHeight: 26, fontSize: 13 };
  const hidden = favorites.length + groups.length - max_sider_favorites;
  return <>
    <NavDisclosure
      isOpen={is_open}
      onOpenChange={open => open ? openPanel() : setOpen(false)}
      icon="star"
      text="Milestones"
      label={list.length > 0 ? String(list.length) : undefined}
      title={collapsed ? undefined : "Search all the milestones"}
      wrap={(row, open) => <SiderHint name="Milestones" content="Results saved to compare with later: yours, the project's, your favorites." hidden={open}>{row}</SiderHint>}
      content={<MilestonesPanel key={initial_search} initialSearch={initial_search} project={project} project_data={project_data} docs_root={docs_root} selected={shown} onSelect={select}/>}
    />
    {!collapsed && groups.slice(0, max_sider_favorites).map(({ section, group }) => <NavItem
      key={`${section}/${group}`}
      icon={<Icon icon="folder-close" size={12} color={Colors.RED5}/>}
      text={group.split('/').join(' / ')}
      title={`Your favorite group of ${section === 'mine' ? 'your milestones' : 'shared milestones'}: ${group}`}
      style={extra}
      onClick={() => openPanel(group)}
    />)}
    {!collapsed && favorites.slice(0, Math.max(0, max_sider_favorites - groups.length)).map(m => <NavRouterItem
      key={m.id}
      to={milestone_path(m)}
      icon={<Icon icon="heart" size={12} color={Colors.RED5}/>}
      text={milestone_name(m)}
      title={`${milestone_name(m)}: your favorite milestone. ${m.notes ?? ''}`}
      active={current.some(c => c.id === m.id)}
      style={extra}
    />)}
    {!collapsed && hidden > 0 && <NavItem
      text={`${hidden} more favorite${hidden > 1 ? 's' : ''}…`}
      style={{ ...extra, fontSize: 12 }}
      onClick={() => openPanel()}
    />}
  </>;
};
