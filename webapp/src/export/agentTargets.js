// The folders the project's agents export to (`qa agent run --export-to NAME=FOLDER`, qaboard/export_agent.py): one
// target per agent and folder name, the agents that run first. The export dialog offers them as "A team machine".
export const export_targets = agents => (agents ?? [])
  .flatMap(agent => (agent.export_roots ?? []).map(root => ({ key: `${agent.name}/${root}`, name: agent.name, root, online: !!agent.online })))
  .sort((a, b) => Number(b.online) - Number(a.online) || a.key.localeCompare(b.key));
