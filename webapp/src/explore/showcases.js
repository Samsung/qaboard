// "Things to try": views worth opening first, that admins list per project (web.showcases, Admin → Settings → Web app).
// The server sends those of the projects the user can read: [{project, title, text, link}], link a path of this server.
import { useMemo } from "react";

import { useSiteConfig } from "../hooks/server";
import { VIEWS, normalize_view } from "../routing/views";

// The project's, in the order admins listed them
export const showcases_of = (showcases, project) => (showcases ?? []).filter(showcase => showcase?.project === project && showcase.title && showcase.link);

export const useShowcases = project => {
  const { showcases } = useSiteConfig();
  return useMemo(() => showcases_of(showcases, project), [showcases, project]);
};

// What a link opens, as an icon: the commit page's view, Trends, Runs, a milestone
export const showcase_icon = link => {
  let url;
  try {
    url = new URL(link, 'http://app.invalid');
  } catch {
    return 'arrow-right';
  }
  const path = url.pathname;
  if (/\/commit\//.test(path)) {
    const view = normalize_view(url.searchParams.get('selected_views') ?? '');
    return VIEWS[view]?.icon ?? 'dashboard';
  }
  if (/\/(trends|history|dashboard)(\/|$)/.test(path)) return 'timeline-line-chart';
  if (/\/runs(\/|$)/.test(path)) return 'lab-test';
  if (/\/milestone\//.test(path)) return 'flag';
  return 'arrow-right';
};
