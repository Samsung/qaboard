// A project's agents (`qa agent run` on its team's machines: docs/design/batch-agents.md), on servers that start no
// batches themselves: they run the batches people start. GET /api/v1/agents?project=
import { useQuery } from '@tanstack/react-query';

import { http } from './api/http';

const none = { enabled: false, agents: [], requests: [] };

// {enabled, exclusive, agents: [{name, online, seen_at, refs, repositories}], requests, has_agents, online}
// `exclusive`: the server starts no batches itself, the agents run them all. False: they run those that ask (run_on).
export const useAgents = project => {
  const query = useQuery({
    queryKey: ['agents', project],
    queryFn: async ({ signal }) => (await http.get('/api/v1/agents', { params: { project }, signal, background: true })).data,
    enabled: !!project,
    staleTime: 30 * 1000,
    // an agent that just started, a request that was taken
    refetchInterval: 30 * 1000,
  });
  const data = query.data ?? none;
  const agents = data.enabled ? (data.agents ?? []) : [];
  return { ...data, agents, has_agents: agents.length > 0, online: agents.filter(agent => agent.online) };
};
