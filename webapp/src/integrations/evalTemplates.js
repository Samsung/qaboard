// The configuration of integrations, with its ${...} filled for a page
import { fill_template } from "./templates";
import { project_web_url } from "../git";

// Apply a function to all elements of a JS object (go into dict, array...)
// Returns a new object/array; does NOT mutate its input. This matters because
// integration configs come from Redux state and are reused across renders:
// mutating them in-place replaces template strings like "${commit.x}" with
// concrete values from the *first* render, so when the user navigates to a
// different commit the template no longer exists and the stale URL is used
// (leading to 404s on artifact links, etc.).
const recursively_apply = function(object, func) {
  if (object === null || typeof object !== 'object') {
    return func(object)
  }
  if (Array.isArray(object)) {
    return object.map(item => recursively_apply(item, func))
  }
  const result = {}
  Object.keys(object).forEach(k => {result[k] = recursively_apply(object[k], func)})
  return result
}

// `${...}` templates are filled by integrations/templates.js: expressions over the page's values, never code


export const make_eval_templates_recursively = ({project, project_data, branch, commit, batch, ...rest }) => {
  let project_repo = (project_data && project_data.data && project_data.data.git && project_data.data.git.path_with_namespace) || '';
  let subproject = project.slice(project_repo.length + 1);
  let project_parts = project.split('/');
  let subproject_parts = subproject.split('/');
  let project_parts_tolower = project.toLowerCase().split('/');
  let subproject_parts_tolower = subproject.toLowerCase().split('/');
  let project_name = project_parts[project_parts.length-1];
  let project_name_tolower = project_name.toLowerCase();
  let context = {
      // integrations' templates use e.g. ${git.web_url}
      git: { ...project_data?.data?.git, web_url: project_web_url(project_data) },
      project,                  // "group/project/my/Subproject"
      subproject,               // "my/Subproject"
      project_name,             // "Subproject"
      project_parts,            // ["group", "project", "my", "Subproject"]
      subproject_parts,         // ["my", "Subproject"]
      project_name_tolower,     // "subproject"
      project_parts_tolower,    // ["group", "project", "my", "subproject"]
      subproject_parts_tolower, // ["my", "subproject"]
      ...rest,
      // branch,
      // commit,
      // batch,
      // user,
  }
  if (batch !== undefined && batch !== null) {
    context.batch = batch.label
  }
  if (branch !== undefined){
    context.branch = branch
    context.branch_slug = slug(branch)
  }
  if (commit?.branch !== undefined) {
    context.commit = {
      ...commit,
      branch_slug: slug(commit.branch),
      // backward compatibility
      ...(commit.artifacts_url !== undefined ? { commit_dir_url: commit.artifacts_url } : {}),
      ...(commit.repo_artifacts_url !== undefined ? { repo_commit_dir_url: commit.repo_artifacts_url } : {}),
    }
  }
  
  return integration => recursively_apply(integration, s => fill_template(s, context));
}

const slug = text => {
  const maxlength = 64
  return text
    .toString()                     // Cast to string
    .slice(0, maxlength - 1)        // truncate to maxlength
    .toLowerCase()                  // Convert the string to lowercase letters
    .trim()                         // Remove whitespace from both sides of a string
    .replace(/[^0-9a-z.=]+/g, '-')  // Remove all non-word chars
    .replace(/--+/g, '-')         // Replace multiple '-' with single '-'
    .replace(/^-+|-+$/g, '');     // Remove excess '-' from both sides of a string
}
