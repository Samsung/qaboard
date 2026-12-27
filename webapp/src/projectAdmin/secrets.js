// The secrets of a project for its integrations (backend/api/project_secrets.py): developers read their names and
// hosts, its owners (and a folder's) change them. Values go to the server and never come back.
import { queryOptions } from "@tanstack/react-query";

import { http } from "../api/http";

const secretsKey = project => ['project-secrets', project];

// {project, can_manage, secrets: [{name, scope, hosts, note, inherited, overridden, can_manage (its scope's owners), created_at, created_by, updated_at,
// updated_by, last_used_at, last_used_by}]}: the project's own and its folders'
export const projectSecretsQuery = project => queryOptions({
  queryKey: secretsKey(project),
  queryFn: async ({ signal }) => {
    const { data } = await http.get('/api/v1/project/secrets', { params: { project }, signal });
    return { project, can_manage: !!data?.can_manage, secrets: data?.secrets ?? [] };
  },
  enabled: !!project,
  staleTime: 30 * 1000,
});

// `scope`: the project, or one of its folders (their owners only). Without `value`, a secret keeps its own.
export const saveSecret = async (queryClient, project, scope, { name, value, hosts, note }) => {
  const { data } = await http.put('/api/v1/project/secrets', { name, hosts, note, ...(value ? { value } : {}) }, { params: { project: scope } });
  await queryClient.invalidateQueries({ queryKey: secretsKey(project) });
  return data.secret;
};

export const deleteSecret = async (queryClient, project, scope, name) => {
  await http.delete(`/api/v1/project/secrets/${encodeURIComponent(name)}`, { params: { project: scope } });
  await queryClient.invalidateQueries({ queryKey: secretsKey(project) });
};

// The project, then its folders: where a secret can be set from its page
export const scopes_of = project => {
  const parts = (project ?? '').split('/').filter(Boolean);
  return parts.map((_, n) => parts.slice(0, parts.length - n).join('/'));
};

export const SECRET_NAME = /^[A-Z][A-Z0-9_]{0,63}$/;

// "Jenkins.example.com, hooks.slack.com\nx" => ["jenkins.example.com", "hooks.slack.com", "x"]
export const parse_hosts = text => [...new Set((text ?? '').split(/[\s,]+/).map(h => h.trim().toLowerCase().replace(/\.$/, '')).filter(Boolean))];

// what people write in qaboard.yaml
export const reference_of = name => `\${secrets.${name}}`;
