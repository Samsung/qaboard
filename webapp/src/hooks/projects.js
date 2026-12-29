// Projects and their branches, from the server
import { useMemo } from "react";
import { useQuery } from "@tanstack/react-query";

import { projectsQuery, projectQuery, branchesQuery } from "../api/queries";
import { usePrefsStore } from "../stores/prefs";
import { default_project } from "../defaults";

export const useProjects = () => useQuery(projectsQuery);

// The project's most recently active branches matching `search`
export const useBranches = (project, search, { enabled = true } = {}) => useQuery({ ...branchesQuery(project, search), enabled: !!project && enabled });

// A project's metadata and configuration, with the user's preferences
export function useProjectData(project) {
  const { data: from_list } = useQuery({ ...projectsQuery, select: projects => projects?.[project] });
  const { data: from_project } = useQuery(projectQuery(project));
  const is_favorite = usePrefsStore(state => !!state.favorites[project]);
  return useMemo(() => {
    // The list of projects has their dates and number of commits, and only qaboard.yaml's `project` from their
    // configuration; /api/v1/project has their whole configuration and metrics.
    return {
      ...default_project,
      ...from_list,
      ...from_project,
      data: { ...default_project.data, ...from_list?.data, ...from_project?.data },
      is_favorite,
      // Until then, its configuration is the defaults (e.g. the reference branch)
      is_loaded: !!(from_list || from_project),
      // its metrics and visualizations are there too
      has_config: !!from_project,
    };
  }, [from_list, from_project, is_favorite]);
}
