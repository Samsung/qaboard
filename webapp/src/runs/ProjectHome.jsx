// A project's page, /<project>: its commits and batches, or its runs (home.js decides)
import { useEffect } from "react";

import { history } from "../routing/router";
import { useProjectData } from "../hooks/projects";
import { useSelected } from "../routing/selection";
import EmptyLoading from "../components/EmptyLoading";
// not on demand: the page would load after this one, and most projects' home is their commits
import CiCommitList from "../commitLists/CiCommitList";
import { useProjectHome, useRunsHomeUrl } from "./home";

const decoded = path => {
  try { return decodeURIComponent(path); } catch { return path; }
};

const ToRuns = ({ url }) => {
  useEffect(() => { history.replace(url); }, [url]);
  return <EmptyLoading/>;
};

const ProjectHome = () => {
  const { project, route, branch, committer } = useSelected();
  const project_data = useProjectData(project);
  // only the bare /<project>: /<project>/commits, and links that say whose commits or which dates, stay the commits
  const is_bare = decoded(window.location.pathname).replace(/\/+$/, '') === `/${project}` && !window.location.search && !branch && !committer && route.is_commits;
  const { home, ready } = useProjectHome(project, project_data, { enabled: is_bare });
  const runs_url = useRunsHomeUrl(project);
  if (is_bare && !ready) return <EmptyLoading/>;
  if (is_bare && home === 'runs') return <ToRuns url={runs_url}/>;
  return <CiCommitList/>;
};

export default ProjectHome;
