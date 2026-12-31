// The recording viewer in QA-Board: the run's robotics recording (MCAP, .rrd) and the reference run's, in the Rerun
// viewer, side by side at the same time, for the standalone viewer, rerun/RecordingViewer.jsx, with the names and
// colors of what the page compares. qaboard.yaml's visualization can say:
// - target_frame: the coordinate frame the 3D views show (else the data's root frame: map, odom...)
// - blueprint: a Rerun blueprint (.rbl) among the run's files, for the views' layout
// - align: start (default: the same time since the start of each recording) or same (the same timestamps)
// - time: where they start, paused: start, end, or seconds since the start (default: playing from the start)
// - camera: above, to see the 3D views from above, both from the same place
// The recordings go to the moment people pick on the card, an event or a point of a plot (moment.js), which comes before `time`.
import { useEffect, useRef } from "react";

import { track } from "../telemetry/analytics";
import { useLabels } from "../comparison/useComparison";
import { RecordingViewer } from "./rerun/RecordingViewer";
import { sizeRange } from "./rerun/files";
import { run_file_url } from "../utils/paths";
import { moment_of } from "./moment";

const px = value => value ? parseInt(String(value), 10) || undefined : undefined;

const RecordingFileViewer = ({ project, output_new, output_ref, path, path_ref, labels, style, height, manifests, target_frame, blueprint, align, time, camera, moment }) => {
  const resolved_labels = useLabels(labels);
  // Usage analytics: whether people have recordings too large for the viewer. Neither their names nor their exact sizes
  const onOutcome = ({ side, size, outcome, anyway }) => {
    const file = side === 'new' ? path : path_ref ?? path;
    track('recording_open', { outcome, format: /\.rrd$/i.test(file) ? 'rrd' : 'mcap', size: sizeRange(size), reference: side === 'reference', anyway }, { project_id: project });
  };
  const recordings = useRef(null);
  const picked = moment_of(moment, { output: output_new, path });
  useEffect(() => { if (picked) recordings.current?.seek(picked.time, picked.side); }, [picked]);
  const src = run_file_url(output_new, path);
  // without the reference's file, we show the new one alone
  const has_ref = !!src && !!output_ref && !output_ref.deleted && output_ref.id !== output_new?.id
    && (!manifests?.reference || !!manifests.reference[path_ref ?? path]);
  const src_ref = has_ref ? run_file_url(output_ref, path_ref ?? path) : undefined;
  if (!src) return null;
  const sizes = { new: manifests?.new?.[path]?.st_size, reference: has_ref ? manifests?.reference?.[path_ref ?? path]?.st_size : undefined };
  return <RecordingViewer
    ref={recordings}
    src={src} src_ref={src_ref} labels={resolved_labels} sizes={sizes}
    height={px(height) ?? px(style?.height) ?? 560}
    target_frame={target_frame}
    blueprint={blueprint ? run_file_url(output_new, blueprint) : undefined}
    blueprint_ref={blueprint && has_ref ? run_file_url(output_ref, blueprint) : undefined}
    align={align === 'same' ? 'same' : 'start'}
    time={time === undefined || time === null ? undefined : String(time)}
    camera={camera === 'above' ? 'above' : undefined}
    onOutcome={onOutcome}
  />;
};

export default RecordingFileViewer;
