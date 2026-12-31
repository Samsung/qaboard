// Which of a run's files named like events (events.jsonl) aren't: their name is a common one, and cards show events
// without being asked. { not_events: [paths], reads_events: we don't know yet }
import { useQueries } from "@tanstack/react-query";

import { is_running } from "../runs/runStatus";
import { fileQuery } from "../api/queries";
import { run_file_url } from "../utils/paths";
import { config_visualizations } from "./controls";
import { is_events_file } from "./events/events";
import { event_views } from "./runView";

const none = Object.freeze([]);

// outputs: qaboard.yaml's. show: what people show and hide (controls.show). Hidden, we don't ask for the file.
export const useEventFiles = ({ outputs, manifest, output, show }) => {
  const views = event_views(config_visualizations(outputs), manifest).filter(view => show?.[view.name] !== false);
  return useQueries({
    // the viewer reads the same files: they are downloaded once
    queries: views.map(({ path }) => fileQuery(run_file_url(output, path), { is_running: is_running(output), responseType: 'text' })),
    // a file we can't read stays: the viewer says why
    combine: queries => {
      const not_events = views.filter((_, i) => typeof queries[i].data === 'string' && !is_events_file(queries[i].data)).map(view => view.path);
      return { not_events: not_events.length > 0 ? not_events : none, reads_events: queries.some(query => query.isPending) };
    },
  });
};
