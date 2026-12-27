// What a project's page, /<project>, opens on: its runs or its commits. The switch on top of both (ProjectViews.jsx) says
// it, and is remembered. Else its runs when they are all it has: code creates them, and the CI never sent results.
// Docs: /docs/user-guide/runs#home
import { useInfiniteQuery } from "@tanstack/react-query";

import { anyBatchQuery } from "../api/queries";
import { usePrefsStore } from "../stores/prefs";
import { has_runs_page, runs_home_url } from "./state";

// { home: 'runs' | 'commits', ready }
export const useProjectHome = (project, project_data, { enabled = true } = {}) => {
  const chosen = usePrefsStore(state => state.projectHome?.[project]);
  const has_runs = has_runs_page(project_data);
  const undecided = enabled && !!project && has_runs && !chosen;
  const { data, isPending } = useInfiniteQuery({ ...anyBatchQuery({ project, origin: 'ci' }), enabled: undecided });
  if (!has_runs) return { home: 'commits', ready: !!project_data?.is_loaded };
  if (chosen) return { home: chosen, ready: true };
  if (isPending) return { home: 'commits', ready: false };
  // when the server didn't answer: the commits
  return { home: data?.pages[0]?.batches?.length === 0 ? 'runs' : 'commits', ready: true };
};

// The link to the project's runs, as the user last looked at them
export const useRunsHomeUrl = project => runs_home_url(project, usePrefsStore(state => state.runsView?.[project]));
