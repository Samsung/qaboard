// One time for a run's card. The control `moment` is the time people picked, by clicking an event (events-viewer.jsx) or a
// plot of a recording's topics (series.jsx): the event is marked, the recordings and the plots' cursor go there. It's in the
// page's link. { run, time, side?, recording? }, or { run, frame } for videos, below:
// - run: the new run's ref: the other cards stay where they are
// - time: in seconds since the start of the recording
// - side: 'reference' when it's the reference's recording that has this time: an event that is gone
// - recording: for runs with several recordings, which one: "drive" for drive.mcap, drive.events.jsonl, drive.series.json
//
// Runs with videos: people click a plot whose horizontal axis is frames (plotly/frames.js), the videos go to that frame and
// the plots mark it. `frame` is the number the project gives it (videos/numbering.js), for all the videos of the run.
import { is_named, ref } from "../publicIds";
import { is_recording, is_video } from "./fileTypes";

// `qa` names what it reads in a recording like it (qaboard/recordings.py)
export const recording_name = path => path.replace(/\.?(events\.jsonl|series\.json|mcap|rrd)$/i, '');

export const has_recording = manifest => Object.keys(manifest ?? {}).some(is_recording);

export const moment_at = (time, { output, path, manifest, side }) => {
  const names = new Set(Object.keys(manifest ?? {}).filter(is_recording).map(recording_name));
  const name = recording_name(path);
  return { run: ref(output), time, ...(side === 'reference' ? { side } : {}), ...(names.size > 1 && names.has(name) ? { recording: name } : {}) };
};

// The moment, if it's about this file of the run. The same object until people pick another one, or this one again
export const moment_of = (moment, { output, path }) =>
  moment !== null && typeof moment === 'object' && Number.isFinite(moment.time) && is_named(output, moment.run)
    && (moment.recording === undefined || moment.recording === recording_name(path ?? '')) ? moment : undefined;

const has_video = manifest => Object.keys(manifest ?? {}).some(is_video);

// What the plots of a run need to go with its videos (plotly/PlotComparison.jsx): undefined when it has none.
// axis: qaboard.yaml's frame_axis
export const plot_frames = ({ output, manifest, moment, axis, onControlsChange }) => onControlsChange && has_video(manifest) ? {
  axis,
  frame: frame_moment_of(moment, output)?.frame,
  onPick: frame => onControlsChange({ moment: frame_moment(frame, output) }),
} : undefined;

const frame_moment = (frame, output) => ({ run: ref(output), frame });

// The moment, if it's a frame of this run. The same object until people pick another one, or this one again
export const frame_moment_of = (moment, output) =>
  moment !== null && typeof moment === 'object' && Number.isFinite(moment.frame) && is_named(output, moment.run) ? moment : undefined;
