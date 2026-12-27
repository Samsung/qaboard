// The list of a run's events in QA-Board (collisions, errors of the planner, timeouts...: events.jsonl): downloads the run's
// file and the reference run's for the standalone list, events/EventsList.jsx, with the names and colors of what the page compares.
//
// Clicking an event sets the control `moment`: { run, time }, in seconds since the start of the recording. It's in the page's
// link, and the card of that run marks the event. Controls are the card's viewers' props (OutputCard.jsx): those that show
// the same recording can follow it.
import { lazy, Suspense, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { is_running } from "../runStatus";
import { fileQuery } from "../api/queries";
import { is_named, ref } from "../publicIds";
import { useLabels } from "../hooks";
import { ViewerError, ViewerLoading } from "./ViewerStates";
import { Callout } from "../components/headings";
import { EventsList } from "./events/EventsList";

const LoadableTextViewer = lazy(() => import('./textViewer'));

// - fallback_to_text: the file was picked by its name (events.jsonl...), without `type: events`: projects can have a file of that
//   name for something else, shown as text
const EventsViewer = ({ output_new, output_ref, path, path_ref, labels, height, moment, onControlsChange, fallback_to_text, ...props }) => {
  const resolved_labels = useLabels(labels);
  // without controls, e.g. in previews, the event is marked but isn't in the link
  const [own_time, setOwnTime] = useState();
  const url_new = output_new?.output_dir_url && path ? `${output_new.output_dir_url}/${path}` : undefined;
  const compared = !!output_ref?.output_dir_url && output_ref.id !== output_new?.id;
  const url_ref = url_new && compared ? `${output_ref.output_dir_url}/${path_ref ?? path}` : undefined;
  const query_new = useQuery(fileQuery(url_new, { is_running: is_running(output_new), responseType: 'text' }));
  // without the reference's file, we show the new one alone: nothing says that its events are new
  const query_ref = useQuery(fileQuery(url_ref, { is_running: is_running(output_ref), responseType: 'text' }));
  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>;
  if (!url_new || query_new.isPending || (url_ref && query_ref.isPending)) return <ViewerLoading height={height}/>;

  const chosen = moment !== null && typeof moment === 'object' && is_named(output_new, moment.run) ? moment.time : undefined;
  const listed_ref = props.manifests?.reference;
  return <EventsList
    text={query_new.data} ref_text={query_ref.isSuccess ? query_ref.data : null} labels={resolved_labels}
    missing_reference={!!listed_ref && !listed_ref[path_ref ?? path]}
    height={height ? parseInt(height, 10) || undefined : undefined}
    moment={onControlsChange ? chosen : own_time}
    onMoment={onControlsChange ? time => onControlsChange({ moment: time === undefined ? undefined : { run: ref(output_new), time } }) : setOwnTime}
    fallback={fallback_to_text ? message => <>
      <Callout compact icon="info-sign" style={{ marginBottom: 6 }}>
        Not a file of events ({message}): shown as text.
      </Callout>
      <Suspense fallback={<ViewerLoading height={height}/>}>
        <LoadableTextViewer {...props} output_new={output_new} output_ref={output_ref} path={path} labels={labels}/>
      </Suspense>
    </> : message => <Callout compact intent="warning" icon="warning-sign">Can't read <code>{path}</code> as events: {message}.</Callout>}
  />;
};

export default EventsViewer;
