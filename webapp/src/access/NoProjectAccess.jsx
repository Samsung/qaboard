// Project pages of projects users can't see: the server answers 403 {reason: "missing_role", required, project,
// owners: [{type, id, name}], can_request} (design/user-management.md, Appendix D.4). We say whom to ask, and link
// to the project's Access page to request a role. Older servers answer {reason: "forbidden_project"} only.
// Before refusing, the server reads the user's groups again (`groups`): we say what it found (MyGroups.jsx).
// Servers that hide projects from outsiders (projects.hide_from_outsiders) answer the same for projects that don't
// exist, without owners, and say so with `may_not_exist`.
import { useQuery } from "@tanstack/react-query";
import { Classes, Intent } from "@blueprintjs/core";

import { Link } from "../routing/router";
import { LinkButton, NonIdealState } from "../components/states";
import { path_segment, useSelected } from "../routing/selection";
import { projectQuery, userQuery, logged_out_user } from "../api/queries";
import { loginUrl } from "../login/api";
import { roleLabel, SubjectName } from "./roles";
import { RefusalGroups } from "./MyGroups";


const no_access_reasons = ['missing_role', 'forbidden_project'];
// private projects answer anonymous users 401 {reason: "sign_in_required"}
export const isNoAccessError = error =>
  (error?.response?.status === 403 && no_access_reasons.includes(error.response.data?.reason))
  || (error?.response?.status === 401 && error.response.data?.reason === 'sign_in_required');

export const NoProjectAccess = ({ project, error }) => {
  const { data: user = logged_out_user } = useQuery(userQuery);
  const data = error?.response?.data ?? {};
  const name = data.project ?? project;
  const owners = Array.isArray(data.owners) ? data.owners : [];
  const required = data.required ? roleLabel(data.required).toLowerCase() : null;
  const may_not_exist = !!data.may_not_exist;
  const access_url = `/${path_segment(project)}/access`;
  return <NonIdealState
    icon="lock"
    title={<span style={{ overflowWrap: 'anywhere' }}>{user.is_logged ? `You don't have access to ${name}` : `Sign in to see ${name}`}</span>}
    description={<div style={{ maxWidth: 520 }}>
      {user.is_logged && (may_not_exist
        ? <p>It doesn't exist, or its owners didn't give you access. If it exists, they get your access request.</p>
        : <p>{required ? `You need the ${required} role to see it.` : "Its owners decide who can see it."}</p>)}
      {owners.length > 0 && <>
        <p style={{ marginBottom: 4 }}>Ask {owners.length === 1 ? 'its owner' : 'one of its owners'}:</p>
        <ul aria-label="Owners" style={{ display: 'inline-block', textAlign: 'left', margin: 0, padding: 0, listStyle: 'none' }}>
          {owners.map(owner => <li key={`${owner.type}:${owner.id}`} style={{ padding: '2px 0' }}><SubjectName subject={owner}/></li>)}
        </ul>
      </>}
      {!user.is_logged && !may_not_exist && <p className={Classes.TEXT_MUTED}>Sign in to see who owns it.</p>}
      {user.is_logged && <RefusalGroups groups={data.groups}/>}
    </div>}
    action={<div style={{ display: 'flex', flexWrap: 'wrap', justifyContent: 'center', gap: 8 }}>
      {user.is_logged
        ? data.can_request !== false && <LinkButton to={access_url} intent={Intent.PRIMARY} icon="key" text="Request access"/>
        : <LinkButton to={loginUrl()} intent={Intent.PRIMARY} icon="log-in" text="Sign in"/>}
      <Link to="/" className={`${Classes.BUTTON} ${Classes.MINIMAL}`}>All projects</Link>
    </div>}
  />;
};


// Project pages show it instead of their content when the project answers 403. The Access page stays: it's where
// users request access.
export const ProjectAccessGate = ({ children }) => {
  const { project, route } = useSelected();
  const { error } = useQuery(projectQuery(project));
  if (!route.is_access && isNoAccessError(error))
    return <div style={{ padding: '90px 16px 40px' }}><NoProjectAccess project={project} error={error}/></div>;
  return children;
};
