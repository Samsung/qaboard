// The switch on top of a project's pages, between its runs across commits, its batches and its commits. The first is there
// when the project's code creates runs. What people pick is what the project opens on next time (src/runs/home.js).
import { SegmentedControl } from "@blueprintjs/core";

import { history } from "../routing/router";
import { path_segment, updateSelected } from "../routing/selection";
import { usePrefsStore } from "../stores/prefs";
import { useRunsHomeUrl } from "../runs/home";

const RUNS = { value: 'runs', label: 'Runs', icon: 'lab-test' };
const LISTS = [{ value: 'batches', label: 'Batches', icon: 'layers' }, { value: 'commits', label: 'Commits', icon: 'git-commit' }];

// Goes to another view: 'runs', 'batches' or 'commits'
export const useProjectView = ({ project, value, has_runs }) => {
  const setListView = usePrefsStore(state => state.setListView);
  const setProjectHome = usePrefsStore(state => state.setProjectHome);
  const runs_url = useRunsHomeUrl(project);
  return view => {
    if (has_runs) setProjectHome(project, view);
    if (view === 'runs') return history.push(runs_url);
    setListView(view);
    if (value === 'runs') history.push(`/${path_segment(project)}/commits?view=${view}`);
    else updateSelected({ list_view: view });
  };
};

export const ProjectViews = ({ value, has_runs, onView }) => <SegmentedControl
  aria-label="List runs, batches or commits"
  size="small"
  options={has_runs ? [RUNS, ...LISTS] : LISTS}
  value={value}
  onValueChange={onView}
/>;
