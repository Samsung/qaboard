// The decision of batches/batchSituation.js, without the web app: nothing is imported here, so that the file browser (files/,
// a light page of its own) can say before people click why Redo can't run. The web app imports batches/batchSituation.js.

// Why the server itself can't: a code of backend/server_runner.py, or null
export const server_problem = (config, redo = false) => {
  const batches = config?.batches;
  if (batches && typeof batches === 'object') return (redo ? batches.redo : batches.start) ?? null;
  // servers from before `batches`
  return config?.server_actions?.batches === false ? 'no_runner' : null;
};

// fnmatch, like the agent matches its --refs (qaboard/agent.py)
const glob = pattern => new RegExp(`^${pattern.split('').map(c => c === '*' ? '.*' : c === '?' ? '.' : c.replace(/[.+^${}()|[\]\\/]/g, '\\$&')).join('')}$`);
export const ref_matches = (branch, pattern) => glob(pattern).test(branch);

// The branches an agent runs: its --refs, '*' with --all-branches, else the repository's default branch
export const agent_refs = (agent, default_branch) => {
  if (Array.isArray(agent?.refs) && agent.refs.length > 0) return agent.refs;
  return default_branch ? [default_branch] : null;
};

/**
 * {who, blocked, reason, redo, agents, agent, dispatch, branch_note}
 * - who: 'server' (its runner), 'agent' (an agent that is running), 'ci' (a CI job QA-Board starts to be the agent),
 *   'none' (nothing: blocked), 'unknown' (the agents are loading).
 * - blocked: nothing can run it from here: the server would refuse. `reason` says why: a code of server_problem(),
 *   or 'agents_offline', 'agents_expired', 'agent_offline', 'unknown_agent', 'no_agent'.
 * - agents: the names of the agents concerned (those running, or those that aren't); agent: the one asked for.
 * - branch_note: {branch, refs} when the agents that would run it only run other branches: they may refuse it.
 * `agents`: useAgents(); `run_on`: 'agent' or 'agent:<name>' where people chose; branch: the commit's;
 * default_branch: the repository's (agents run it by default).
 */
export const situation_of = ({ config, agents, redo = false, run_on, branch, default_branch }) => {
  const problem = server_problem(config, redo);
  // the server starts no batches itself: the project's agents run them all (backend/agents.py exclusive())
  const exclusive = agents?.exclusive ?? server_problem(config) === 'no_runner';
  const name = typeof run_on === 'string' && run_on.startsWith('agent:') ? run_on.slice(6) : null;
  const asked = !redo && (run_on === 'agent' || !!name);
  const base = { redo, agents: [], agent: name, dispatch: null, branch_note: null };
  if (agents?.loading && (exclusive || asked)) return { ...base, who: 'unknown', blocked: false, reason: null };
  // (agents started with --export-to alone write exports, and run no batches)
  const list = (agents?.agents ?? []).filter(a => a.batches !== false);
  if (!asked && !(exclusive && list.length > 0)) {
    return problem
      ? { ...base, who: 'none', blocked: true, reason: problem }
      : { ...base, who: 'server', blocked: false, reason: null };
  }
  const blocked = (reason, names = []) => ({ ...base, who: 'none', blocked: true, reason, agents: names });
  let running;
  if (name) {
    const agent = list.find(a => a.name === name);
    if (!agent) return blocked('unknown_agent');
    if (!agent.online) return blocked(agent.expired ? 'agents_expired' : 'agent_offline', [name]);
    running = [agent];
  } else {
    if (list.length === 0) return blocked('no_agent');
    running = list.filter(a => a.online);
    if (running.length === 0) {
      if (list.every(a => a.expired)) return blocked('agents_expired', list.map(a => a.name));
      // a CI job is the agent: QA-Board starts it with the batch (backend/agent_dispatch.py)
      if (agents?.dispatch) return { ...base, who: 'ci', blocked: false, reason: null, dispatch: agents.dispatch };
      return blocked('agents_offline', list.filter(a => !a.expired).map(a => a.name));
    }
  }
  // agents run commits of their branches only: said before, the agent's refusal would come after
  const refs = running.map(a => agent_refs(a, default_branch));
  const branch_note = branch && refs.every(r => r && !r.some(p => ref_matches(branch, p)))
    ? { branch, refs: [...new Set(refs.flat())] }
    : null;
  return { ...base, who: 'agent', blocked: false, reason: null, agents: running.map(a => a.name), branch_note };
};


const listed = names => names.length <= 1 ? (names[0] ?? '') : `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;

// The reason in one sentence, e.g. next to a disabled button or in a menu. null when nothing blocks.
export const blocked_summary = situation => {
  if (!situation?.blocked) return null;
  const { reason, redo, agents = [], agent } = situation;
  const what = redo ? 'redo runs' : 'start batches';
  switch (reason) {
    case 'no_runner':
      return `This QA-Board server doesn't ${what} itself, and no agent runs this project's.`;
    case 'unknown_runner':
      return `This QA-Board server can't ${what}: its setting for where they run isn't valid.`;
    case 'no_lsf_bridge':
      return "This QA-Board server redoes runs on LSF through its LSF bridge, which isn't set up.";
    case 'agents_offline':
      return `The project's agents run its batches, and none is running now (${listed(agents)}).`;
    case 'agents_expired':
      return `The token of the project's agent${agents.length > 1 ? 's' : ''} expired (${listed(agents)}).`;
    case 'agent_offline':
      return `The agent ${agent} isn't running.`;
    case 'unknown_agent':
      return `The project has no agent named ${agent}.`;
    case 'no_agent':
      return "The project has no agent.";
    default:
      return `QA-Board can't ${what} here.`;
  }
};

// Which of the things people can do apply: start an agent ('agent'), run `qa batch` themselves ('terminal'), ask the
// server's administrators ('admins'), choose another agent ('other_agent')
export const remedies = situation => {
  if (!situation?.blocked) return [];
  switch (situation.reason) {
    case 'no_runner': return ['agent', 'terminal', 'admins'];
    case 'unknown_runner':
    case 'no_lsf_bridge': return ['terminal', 'admins'];
    case 'agents_offline':
    case 'agents_expired': return ['agent', 'terminal'];
    case 'agent_offline':
    case 'unknown_agent': return ['agent', 'other_agent', 'terminal'];
    case 'no_agent': return ['agent', 'other_agent', 'terminal'];
    default: return ['terminal'];
  }
};

// What `qa agent run --repos` takes for the project's repository: host/path, e.g. github.com/acme/app
export const repos_pattern = web_url => {
  try {
    const url = new URL(web_url);
    const path = url.pathname.replace(/^\/+|\/+$/g, '').replace(/\.git$/, '');
    return url.host && path ? `${url.host.toLowerCase()}/${path}` : null;
  } catch {
    return null;
  }
};
