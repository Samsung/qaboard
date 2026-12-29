// The commit's code on its git server
import { Icon } from "@blueprintjs/core";

import { NavDivider, NavItem, NavLink } from "../components/SiderNav";
import { repo_url, has_web_page, tree_url, commit_url, commits_url as git_commits_url } from "../git";
import { SiderPages } from "./pages";

// Links to the code on the git host. Clicking opens the most useful page (the commit, or the branch's files),
// its caret lists the others: the commit's changes and files, the subproject's folder, the branch, the repository.
const external = { target: "_blank", rel: "noopener noreferrer" };
const short_sha = sha => sha?.slice(0, 8);
// unpushed: { sha, base } when runs say their commit isn't pushed: the git host doesn't have it, links to it would 404.
// base: the last pushed commit they started from, when known
// artifacts: the entry of the commit's Artifacts view, as a function of whether it's in the menu, or alone when the code
// has no web page
export const CodeMenu = ({ project, project_data, commit, branch, unpushed, artifacts }) => {
  if (!has_web_page(project_data))
    return artifacts?.(false) ?? null;
  const project_repo = project_data.data?.git?.path_with_namespace || '';
  // monorepos: projects can be a folder of their repository
  const subproject = project_repo && project.startsWith(`${project_repo}/`) ? project.slice(project_repo.length + 1) : '';
  const repo = repo_url(project_data);
  const sha = commit?.id;
  const base = unpushed?.base;
  const items = [
    sha && { icon: "git-commit", text: <>Changes in <code>{short_sha(sha)}</code></>, href: commit_url(project_data, sha), disabled: !!unpushed },
    sha && { icon: "folder-close", text: <>Files at <code>{short_sha(sha)}</code></>, href: tree_url(project_data, sha), disabled: !!unpushed },
    sha && subproject && { icon: "folder-open", text: <>{subproject} at <code>{short_sha(sha)}</code></>, href: tree_url(project_data, sha, subproject), disabled: !!unpushed },
    base && { icon: "git-commit", text: <>Last pushed commit, <code>{short_sha(base)}</code></>, href: commit_url(project_data, base) },
    branch && { icon: "folder-close", text: <>Files on {branch}</>, href: tree_url(project_data, branch) },
    branch && subproject && { icon: "folder-open", text: <>{subproject} on {branch}</>, href: tree_url(project_data, branch, subproject) },
    branch && { icon: "git-branch", text: <>Commits on {branch}</>, href: git_commits_url(project_data, branch) },
    { icon: "git-repo", text: "Repository", href: repo },
  ].filter(Boolean);
  // the commit, else the project's folder on the branch
  const pushed_sha = unpushed ? null : sha;
  const pushed_ref = pushed_sha ?? branch;
  const main = pushed_sha
    ? (subproject ? tree_url(project_data, pushed_sha, subproject) : commit_url(project_data, pushed_sha))
    : (pushed_ref && subproject ? tree_url(project_data, pushed_ref, subproject) : repo);
  const icon = sha ? "git-commit" : "git-repo";
  return <SiderPages
    icon={icon}
    text="Code"
    toggleLabel="More links to the code"
    link={<NavLink
      icon={icon}
      text="Code"
      href={main}
      {...external}
      title={pushed_sha ? "The commit on your git host. The caret lists its files, branch and repository" : "The code on your git host. The caret lists more links"}
    />}
  >
    {unpushed && <NavItem disabled icon="warning-sign" text={<>Not pushed: the git host doesn't have <code>{short_sha(unpushed.sha ?? sha) || 'this commit'}</code> yet</>}/>}
    {items.map(({ icon, text, href, disabled }) => disabled
      ? <NavItem key={href} icon={icon} text={text} disabled title="Not on the git host yet"/>
      : <NavItem key={href} icon={icon} text={text} href={href} {...external} labelElement={<Icon icon="share" size={12}/>}/>)}
    {artifacts && <><NavDivider/>{artifacts(true)}</>}
  </SiderPages>
}
