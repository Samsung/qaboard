// The audio viewer in QA-Board: the run's file and the reference run's, for the standalone viewer, audio/AudioViewer.jsx,
// with the names and colors of what the page compares. It downloads and decodes the files itself.
import { useState } from "react";
import { Button } from "@blueprintjs/core";

import { useLabels, usePage } from "../comparison/useComparison";
import { AudioViewer } from "./audio/AudioViewer";
import { isRegion } from "./audio/regions";
import { file_state, state_of_file } from "./fileState";
import { usePutAway } from "./putAway";
import { usePrefsStore } from "../stores/prefs";
import { run_file_url } from "../utils/paths";
import { is_time_region, run_view } from "./runView";
import { useTimedAnnotations } from "./timedAnnotations";

// what people chose, for all the sounds
const useAudioPrefs = () => ({
  waveform_db: usePrefsStore(state => state.audioWaveformDb),
  onWaveformDb: usePrefsStore(state => state.setAudioWaveformDb),
});

// what identifies a file's contents, from its run's manifest: decoded tracks are cached by it
const version_of = entry => entry ? entry.md5_data ?? entry.md5 ?? (entry.st_size !== undefined ? `${entry.st_size}:${entry.st_mtime ?? ''}` : undefined) : undefined;

// The moments to listen to, from the run's input's metadata or its configurations: [{ label, start, end }]
const cache = new WeakMap();
export const timeRegions = output => {
  // the same answer for the same run
  const { roi } = run_view(output).images;
  if (!cache.has(roi)) cache.set(roi, roi.filter(is_time_region).map(({ label, start, end }) => ({ label: label === undefined ? undefined : String(label), start, end })).filter(isRegion));
  return cache.get(roi);
};

const VIEWS = ['waveform', 'spectrogram'];
// to the millisecond: links stay short
const round = seconds => Math.round(seconds * 1000) / 1000;
// - caption, caption_ref: e.g. the samples' captions in logged media
// - height: of each track, in pixels
// - view, mode: from qaboard.yaml, what shows at first: `view: spectrogram`, `mode: difference` as for images
// - audio_view, audio_difference: what people chose, for all the sounds of the page, and audio_region: the part of one
//   sound they selected. Controls (./controls.js), so the page's link has them. Without onControlsChange, e.g. in a
//   preview, the viewer keeps its own
// - compact: a row with play and A/B, for grids of sounds, that expands in place, or calls onExpand
const AudioFileViewer = ({
  output_new, output_ref, path, path_ref, labels, height, caption, caption_ref, compact, onExpand, manifests,
  view, mode, audio_view, audio_difference, audio_region, onControlsChange,
}) => {
  const [own, setOwn] = useState({});
  const chosen = onControlsChange ? { audio_view, audio_difference } : own;
  const choose = changes => onControlsChange ? onControlsChange(changes) : setOwn(own => ({ ...own, ...changes }));
  const linked_region = state_of_file(audio_region, output_new, path);
  const saveRegion = region => {
    // cleared here: the link may have another sound's by now
    if (!region && !linked_region) return;
    onControlsChange?.({
      audio_region: file_state(output_new, path, region && { start: round(region.start), end: round(region.end), ...(region.loop ? {} : { loop: false }) }),
    });
  };
  const resolved_labels = useLabels(labels);
  const prefs = useAudioPrefs();
  const paused = usePutAway();
  // what people marked on the run's input. Not on the rows of a grid of sounds
  const { regions: annotations, toggle } = useTimedAnnotations(output_new, usePage()?.project, { enabled: !compact });
  const src = run_file_url(output_new, path);
  // without the reference's file, we show the new one alone
  const has_ref = !!src && !!output_ref && !output_ref.deleted && output_ref.id !== output_new.id;
  const src_ref = has_ref ? run_file_url(output_ref, path_ref ?? path) : undefined;
  if (!src) return null;
  return <AudioViewer
    {...prefs} paused={paused}
    src={src} src_ref={src_ref} labels={resolved_labels} caption={caption} caption_ref={caption_ref}
    height={height ? parseInt(height, 10) || undefined : undefined} compact={compact} onExpand={onExpand}
    version={version_of(manifests?.new?.[path])} version_ref={has_ref ? version_of(manifests?.reference?.[path_ref ?? path]) : undefined}
    live={!!output_new?.is_running || !!(has_ref && output_ref.is_running)}
    view={[chosen.audio_view, view].find(name => VIEWS.includes(name)) ?? 'waveform'}
    onViewChange={value => choose({ audio_view: value })}
    difference={(chosen.audio_difference ?? mode === 'difference') === true}
    onDifferenceChange={value => choose({ audio_difference: value })}
    region={isRegion(linked_region) ? linked_region : undefined}
    onSelectionChange={saveRegion}
    regions={timeRegions(output_new)}
    editableRegions={annotations}
    tools={toggle && <Button size="small" variant="minimal" icon="annotation" {...toggle}/>}
  />;
};

// A file that isn't a run's, by its URL: an input (src/inputs/InputViewer.jsx). The other props are the annotations' (AudioViewer's)
export const AudioUrlViewer = ({ src, name, height, ...annotations }) => <AudioViewer {...annotations} {...useAudioPrefs()} src={src} labels={useLabels({ new: name })} height={height}/>;

export default AudioFileViewer;
