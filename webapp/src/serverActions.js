// What the server does for projects beyond storing and showing their results: its admins turn actions off
// (/api/v1/config's `server_actions`, backend/server_actions.py). The server refuses anyway: here we don't offer
// what it would refuse. Servers from before these settings answer nothing: everything is on.
export const action_off = (site_config, action) => site_config?.server_actions?.[action] === false;

// The action an integration's button needs, if it's a button (links to pages need none)
export const integration_action = integration => {
  if (integration?.gitlabCI || integration?.githubActions || integration?.jenkins) return 'ci_jobs';
  if (integration?.webhook && !integration?.href) return 'webhooks';
  return null;
};

export const off_hints = {
  ci_jobs: "This server doesn't start CI jobs: its administrators turned it off. Start the job from your CI's pages.",
  webhooks: "This server doesn't send webhooks: its administrators turned it off.",
};
