// A project's agents (`qa agent run` on its team's machines: docs/design/batch-agents.md), on servers that start no
// batches themselves: they run the batches people start. GET /api/v1/agents?project=
// Whether a batch can run, and who runs it, is decided with them in batches/batchSituation.js.
import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';

import { http } from '../api/http';

const none = { enabled: false, agents: [], requests: [] };

// {enabled, exclusive, wait_minutes, agents: [{name, online, seen_at, refs, repositories, export_roots}], requests, dispatch, has_agents, online, loading}
// `wait_minutes`: how long a batch waits when no agent can take it, then it expires. 0: until one comes.
// `exclusive`: the server starts no batches itself, the agents run them all. False: they run those that ask (run_on).
// `dispatch`: the CI workflow QA-Board starts when none is online, if any. `loading`: not known yet.
// `enabled: false`: not asked, for those who only need them on some servers (batches/batchSituation.js)
// 120 => "2 hours": in the biggest unit that divides it. Units by their minutes.
export const wait_units = [['days', 24 * 60], ['hours', 60], ['minutes', 1]];
export const waitParts = minutes => {
  const [unit, size] = wait_units.find(([, size]) => minutes > 0 && minutes % size === 0) ?? ['minutes', 1];
  return { count: minutes / size, unit };
};
export const waitText = minutes => {
  const { count, unit } = waitParts(minutes);
  return `${count} ${count === 1 ? unit.slice(0, -1) : unit}`;
};

export const useAgents = (project, { enabled = true } = {}) => {
  const query = useQuery({
    queryKey: ['agents', project],
    queryFn: async ({ signal }) => (await http.get('/api/v1/agents', { params: { project }, signal, background: true })).data,
    enabled: !!project && enabled,
    staleTime: 30 * 1000,
    // an agent that just started, a request that was taken
    refetchInterval: 30 * 1000,
  });
  const { data: answer, isLoading: loading } = query;
  return useMemo(() => {
    const data = answer ?? none;
    const agents = data.enabled ? (data.agents ?? []) : [];
    return { ...data, agents, has_agents: agents.length > 0, online: agents.filter(agent => agent.online), loading };
  }, [answer, loading]);
};
