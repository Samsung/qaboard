// Whether a batch started from the web app (Run tests / tuning, automated tuning, Run again) or runs redone from it
// can run, who runs it, and what to tell people before they click. One place for every button that starts a batch or
// redoes runs; batches/BatchesUnavailable.jsx says it. The rules are in batches/batchRules.js, here they get the page's data.
// They follow the server's own decisions:
// - /api/v1/config's `batches`: why the server can't start batches or redo runs itself (backend/server_runner.py
//   problem()): no_runner, unknown_runner, no_lsf_bridge. Older servers only say `server_actions.batches`.
// - the project's agents (batches/agents.js; backend/agents.py wanted() and refusal()): where the server starts none
//   (no_runner), they run all the project's batches and redos; elsewhere the batches sent to them (`run_on`).
import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';

import { useAgents } from './agents';
import { useProjectData } from '../hooks/projects';
import { useSiteConfig } from '../hooks/server';
import { projectQuery } from '../api/queries';
import { project_web_url } from '../git';
import { repos_pattern, server_problem, situation_of } from './batchRules';

// the rules, for everyone who has the web app's hooks
export * from './batchRules';


// The situation of a project's batches (or redos), for its commit (whose branch agents may not run)
export const useBatchSituation = (project, { redo = false, run_on, commit } = {}) => {
  const config = useSiteConfig();
  // agents matter where the server starts no batches, or where people send it to one
  const needs_agents = server_problem(config) === 'no_runner' || !!run_on;
  const agents = useAgents(project, { enabled: needs_agents });
  // (agents run its default branch)
  const { data: project_data } = useQuery({ ...projectQuery(project), enabled: !!project && needs_agents });
  const default_branch = project_data?.data?.git?.default_branch;
  const branch = commit?.branch;
  return useMemo(
    () => situation_of({ config, agents, redo, run_on, branch, default_branch }),
    [config, agents, redo, run_on, branch, default_branch],
  );
};

// The repository's host/path and the server's URL, for the agent's command
export const useAgentCommand = project => {
  const project_data = useProjectData(project);
  const repos = repos_pattern(project_web_url(project_data));
  const server = typeof window !== 'undefined' ? window.location.origin : 'https://qaboard.example.com';
  return [
    `export QABOARD_URL=${server}`,
    "export QABOARD_AGENT_TOKEN=qab_svc_...   # the agent's token",
    `qa agent run --repos '${repos ?? '<host>/<group>/*'}'`,
  ].join('\n');
};
