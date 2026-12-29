// Milestone links open the milestone's results:
//   /<project>/milestone/<number>-<label>                     the milestone, as the new results
//   /<project>/milestone/<number>-<label>?vs=<number>-<label>     compared with another milestone
//   ...?vs=<number>-<label>&vs=<number>-<label>                   with several, stacked as references
// When one of them doesn't exist anymore (or can't be seen), we say which, and what users can do.
import { useEffect, useRef } from "react";
import { useQuery, useQueries } from "@tanstack/react-query";
import { Classes, Intent } from "@blueprintjs/core";

import { history, useRouter } from "../routing/router";
import { useSelected } from "../routing/selection";
import { errorTitle } from "../api/http";
import { CannotShow, LinkButton, NonIdealState } from "../components/states";
import { toaster } from "../toaster";
import { milestoneQuery, milestone_id_from_path, milestone_name_from_path, milestone_location, milestone_name, milestone_path } from "./api";
import { openManageMilestones } from "./ManageMilestones";
import { usePageTitle, join_title, project_name } from "../routing/pageTitle";


// “best denoiser” (#12): what the link said about the milestone
const describe = (id, path) => {
  if (id === null) return `“${path ?? ''}”`;
  const name = milestone_name_from_path(path);
  return name ? `“${name}” (#${id})` : `#${id}`;
};

// Why we can't open a milestone: deleted, not allowed, or the link is wrong. What <CannotShow> takes.
const problem = (id, path, error) => id === null
  ? { status: 404, name: describe(id, path), hint: 'Milestone links look like /<project>/milestone/12-its-name.' }
  : { error, name: describe(id, path), hint: 'It may have been deleted. Its results may still be there: look for its commit, or ask who shared the link.' };


// below the project's bar, which is fixed
const Below = ({ children }) => <div style={{ padding: '90px 16px 40px' }}>{children}</div>;

const MilestonePage = () => {
  const { match } = useRouter();
  const { project, query } = useSelected();
  const path = match.params.name;
  // the references: ?vs= once or several times
  const vs_paths = [query.vs ?? []].flat().filter(v => typeof v === 'string');
  const id = milestone_id_from_path(path);
  const vs_ids = vs_paths.map(milestone_id_from_path);
  usePageTitle(join_title(milestone_name_from_path(path) || 'Milestone', project_name(project)));
  const main = useQuery(milestoneQuery(project, id));
  const references = useQueries({ queries: vs_ids.map(vs_id => milestoneQuery(project, vs_id)) });
  const vs_problems = vs_paths.map((_, i) => vs_ids[i] === null || !!references[i].error);
  const ready = main.data && references.every((r, i) => r.data || vs_problems[i]);
  // we leave this page once: after that, the URL no longer says what to open
  const redirected = useRef(false);

  useEffect(() => {
    if (!ready || redirected.current) return;
    redirected.current = true;
    const found = references.filter((_, i) => !vs_problems[i]).map(r => r.data);
    vs_paths.forEach((vs_path, i) => {
      if (!vs_problems[i]) return;
      const { error, status, name } = problem(vs_ids[i], vs_path, references[i].error);
      const title = errorTitle(status ? { response: { status } } : error, `the milestone ${name}`);
      const instead = found.length > 0 ? 'the results are compared with the other milestones' : 'the results are compared with the default reference instead';
      toaster.show({ message: `${title}: ${instead}.`, intent: Intent.WARNING, icon: 'warning-sign', timeout: 10000 });
    });
    history.replace(milestone_location(main.data, found));
  });

  const reference = references.find(r => r.data) ?? {};
  if (id === null || main.error) {
    // the page's title: nothing else shows
    return <Below><CannotShow
      level={1}
      {...problem(id, path, main.error)}
      refetch={main.refetch}
      kind="milestone"
      ask="the project's owners"
      list={{ onClick: () => openManageMilestones({ project }), text: 'All milestones' }}
      actions={reference.data && <LinkButton to={milestone_path(reference.data)} intent={Intent.PRIMARY} icon="star" text={<>Open the other milestone, “{milestone_name(reference.data)}”</>}/>}
    /></Below>;
  }
  return <Below><NonIdealState level={1} icon="star" title={<span className={Classes.SKELETON}>Opening the milestone</span>}/></Below>;
};

export default MilestonePage;
