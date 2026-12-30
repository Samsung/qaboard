// Every URL the app's pages don't take is a project's page (src/routing/routes.js): when the server has no such project
// (404), users get a 404 page instead of an empty project. The Access page stays: grants can be on groups of projects.
// /group lists the projects below it (explore/GroupPage.jsx), when it isn't a project that they can see. So do the pages it would
// have if it were a project (/group/trends...): signed-out visitors aren't asked to sign in to see public projects.
import { Suspense, lazy } from "react";
import { useQuery } from "@tanstack/react-query";

import { projectQuery } from "../api/queries";
import { isNoAccessError } from "../access/NoProjectAccess";
import { GroupPage } from "../explore/GroupPage";
import { useSubprojects } from "../explore/SubprojectsCard";
import { useProjects } from "../hooks/projects";
import { useSelected } from "../routing/selection";
import EmptyLoading from "../components/EmptyLoading";

const NotFoundPage = lazy(() => import("./NotFoundPage"));

const is_not_found = error => error?.response?.status === 404;

// Signed out, or on servers that hide projects (`may_not_exist`), the answer is the same for groups and for private
// projects. Else signed-in users are told whom to ask (access/NoProjectAccess.jsx)
const may_be_group = error => is_not_found(error)
  || (isNoAccessError(error) && (error.response.status === 401 || !!error.response.data?.may_not_exist));

const GroupGate = ({ project, error, is_home, children }) => {
  const { isPending } = useProjects();
  const subprojects = useSubprojects(project);
  // not a refusal, then the list
  if (isPending)
    return <EmptyLoading/>;
  if (subprojects)
    return <GroupPage key={project} group={project} subprojects={subprojects} is_home={is_home}
      can_request={error.response.status === 403 && error.response.data?.can_request !== false}/>;
  return children;
};

export const ProjectNotFoundGate = ({ children }) => {
  const { project, route } = useSelected();
  const { error } = useQuery(projectQuery(project));
  const page = !route.is_access && is_not_found(error)
    ? <Suspense fallback={<EmptyLoading/>}><NotFoundPage project={project}/></Suspense>
    : children;
  // the Access page stays for groups: people get roles on them
  if (!route.is_access && may_be_group(error))
    return <GroupGate project={project} error={error} is_home={!!route.is_home}>{page}</GroupGate>;
  return page;
};
