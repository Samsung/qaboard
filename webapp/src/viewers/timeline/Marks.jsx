// The lines over a track or a waveform while people mark something: where the next region starts, where the pointer would put
// an end, and what an end snapped to. The props are the timeline's (Timeline.jsx)
import { barBox } from './intervals';

export const Marks = ({ what, drag, shown, width, guide = null }) => {
  const { pending, drawing, drawing_label } = what;
  const x = t => (t - shown.start) / (shown.end - shown.start) * width;
  const in_view = t => t !== null && t !== undefined && t >= shown.start && t <= shown.end;
  const band = pending !== null && guide !== null && drawing && !drag ? barBox({ start: Math.min(pending, guide), end: Math.max(pending, guide) }, shown, width, 1) : null;
  return <>
    {band && <div className="qa-timeline-band" style={{ left: band.left, width: band.width, '--qa-timeline-color': drawing_label?.color ?? undefined }}/>}
    {in_view(pending) && <div className="qa-timeline-pending" style={{ left: x(pending) }}/>}
    {drag ? in_view(drag.point) && <div className="qa-timeline-snapped" style={{ left: x(drag.point) }}/>
      : drawing && in_view(guide) && <div className="qa-timeline-guide" style={{ left: x(guide) }}/>}
  </>;
};
