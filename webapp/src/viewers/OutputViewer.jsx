import React, { Suspense, useState } from "react";
import {
  Button,
} from "@blueprintjs/core";

import { useLabels } from "../comparison/useComparison";
import { useSiteConfig } from "../hooks/server";
import { is_image } from "./images/utils"
import { is_series } from "./series/series"
import { is_flame_graph, is_test_report, is_allure_result, is_benchmarks, is_audio, is_transcript, is_recording, is_trajectory, is_events, is_volume, is_maybe_volume, is_field, is_maybe_field, is_tiff, is_csv, is_touchstone, is_maybe_spice, is_binary, is_surely_text } from "./fileTypes"
import { LoadingRoom, is_plot } from "./loadingRoom"
import { ErrorBoundary } from "../components/ErrorBoundary"
import { ViewerErrorFallback } from "../components/ErrorFallback"
import { loadable } from "../utils/loadable"

// Viewers are loaded on demand, and shown as soon as their code is there (lazy() would wait: see utils/loadable.tsx).
// Meanwhile, about their space: the card doesn't jump when they arrive.
// type: the visualizations' type it's for, when their room depends on it: the viewers' props don't always say it
const viewer = (loader, type) => loadable(loader, { fallback: props => <LoadingRoom {...props} type={props.type ?? type}/> });



const LoadableTextViewer = viewer(() => import('./textViewer' /* webpackChunkName: "text-viewer" */));
const LoadableImageViewer = viewer(() => import('./images/QaboardImageViewer'), 'image');
const LoadableVideoViewer = viewer(() => import('./videos/VideoViewer' /* webpackChunkName: "video-viewer" */));
const LoadableHtmlViewer = viewer(() => import('./html' /* webpackChunkName: "html-viewer" */));
const LoadableBitAccuracyViewer = viewer(() => import('./bit_accuracy/bitAccuracyViewer' /* webpackChunkName: "bit-accuracy-viewer" */));
const LoadablePlotlyViewer = viewer(() => import('./plotly' /* webpackChunkName: "plotly-viewer" */), 'plotly/json');
const LoadableTofViewer = viewer(() => import('./tof/TofOutputCard' /* webpackChunkName: "tof-viewer" */));
const LoadablePointCloudViewer = viewer(() => import('./pointcloud/PointCloudViewer' /* webpackChunkName: "pointcloud-viewer" */));
// 3D volumes (NIfTI, MRC): slices of the new run's and the reference's, with label maps over them
const LoadableVolumeViewer = viewer(() => import('./volume/VolumeViewer'));
// 2D fields of numbers (NumPy arrays...): the image viewer, with their values, one color scale, and their difference in their unit
const LoadableFieldViewer = viewer(() => import('./fields/FieldViewer'));
const LoadableSlamViewer = viewer(() => import('./slam/SlamOutputCard' /* webpackChunkName: "slam-viewer" */), '6dof/txt');
const LoadableFlameGraphViewer = viewer(() => import('./flame-graph' /* webpackChunkName: "flame-graph-viewer" */));
const LoadableJunitViewer = viewer(() => import('./junit/JunitViewer'));


// The viewers in their own folder (src/image-viewer, benchmarks, flamegraph, audio, transcript) are standalone components: the app only loads
// their adapters, lazily, and they import nothing from the app (viewers/__tests__/isolation.test.js)
const LoadableBenchmarksViewer = viewer(() => import('./benchmarks-viewer'));
const LoadableAudioViewer = viewer(() => import('./audio-viewer'));
const LoadableTranscriptViewer = viewer(() => import('./transcript-viewer'));
// Robotics recordings (MCAP, .rrd) in the Rerun viewer (WebAssembly, loaded when the card is on screen)
const LoadableRecordingViewer = viewer(() => import('./recording-viewer'));
// What happened during the run and when, against the reference (events.jsonl)
const LoadableEventsViewer = viewer(() => import('./events-viewer'));

// What runs logged while they ran, e.g. a training's loss per step: series.json (written by run.log() in Python, see
// qaboard/series.py), series.jsonl, train.series.json... Other names need `type: series`. Files picked by their name
// that aren't series files are shown as text.
const LoadableSeriesViewer = viewer(() => import('./series'));
// What runs logged at their steps besides numbers: images, audio, tables, histograms... (media.jsonl, qaboard/media.py)
const LoadableLoggedMedia = viewer(() => import('./media/LoggedMedia'));
// Tables saved as text (.csv, .tsv): curves on the reference's axes, or a table whose rows are matched with its rows
const LoadableCsvViewer = viewer(() => import('./csv-viewer'));
// Curves from the files of circuits: S-parameters (Touchstone), and SPICE's raw files
const LoadableSignalsViewer = viewer(() => import('./signals-viewer'));
// Any binary file: what it may be, what changed, and its bytes. Read by parts: large files aren't downloaded whole
const LoadableBinaryViewer = viewer(() => import('./binary-viewer'));
// Files named .raw: SPICE's, else `other`
const LoadableRawViewer = viewer(() => import('./raw-viewer'));
// Files named .tif: fields of numbers, else `other`
const LoadableTiffViewer = viewer(() => import('./tiff-viewer'));

// The code of the viewers that show most often, as soon as we know the project's visualizations: else it's only asked once
// the commit, then the files of its first run are there. views: config_visualizations()
// Not Plotly itself: it's big, slow to start, and runs often don't have all the plots their project lists.
export const preloadViewers = views => {
  if (views.some(is_image)) LoadableImageViewer.preload();
  if (views.some(is_plot)) LoadablePlotlyViewer.preload();
};

// labels: what the viewers call the new and reference results, and their colors, by default those of the page
// (useComparison().labels): milestones' names, what users called them...
// others: the references shown together with the one compared, with their run and its files (see OutputCard). Only the
// image, Plotly, CSV and signals viewers show them: the other viewers compare with the reference, and don't get them.
const OutputViewer = props_ => {
    const [image_viewer, setImageViewer] = useState('image')
    const { docs_root } = useSiteConfig();
    const labels = useLabels(props_.labels);

    const { type, output_ref, others, ...props_rest } = props_;
    const props = { ...props_rest, labels };
    const maybe_output_ref = (props_.show_reference === undefined || props_.show_reference) ? output_ref : undefined;
    const maybe_others = props_.show_reference === undefined || props_.show_reference ? others : undefined;
    let shown;
    if (!type && is_touchstone(props_.path)) {
      shown = <LoadableSignalsViewer {...props} format="touchstone" output_ref={maybe_output_ref} others={maybe_others}/>;
    } else if (is_image(props_)) {
      if (props_.path.endsWith('hex')) {
        shown = <>
          <div><Button size="small" variant="minimal" icon={image_viewer === 'image' ? 'numerical' : 'media'} onClick={() => setImageViewer(image_viewer === 'image' ? 'text' : 'image')}>{image_viewer === 'image' ? 'Show as text' : 'Show as image'}</Button></div>
          <div>
          {image_viewer === 'text' ? 
              <LoadableTextViewer renderSideBySide={false} {...props} type={type} output_ref={output_ref}/>
            : <LoadableImageViewer {...props} output_ref={maybe_output_ref} others={others}/>
          }
          </div>
        </>
      } else {
        shown =  <LoadableImageViewer {...props} output_ref={maybe_output_ref} others={others}/>
      }
    } else
    // the types it knows: also VIEWER_TYPES in qaboard/evidence/outputs.py, for `qa doctor`
    if (!!type) {
      if (type === "6dof/txt")
        shown =  <LoadableSlamViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === "pointcloud/txt")
        shown = <LoadableTofViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === "pointcloud/pcd" || type === "pointcloud/ply" || type === "pointcloud/las")
        shown = <LoadablePointCloudViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === 'volume' || type.startsWith('volume/'))  // volume/nifti
        shown = <LoadableVolumeViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === "plotly/json" || type === "plotly/html")
        shown = <LoadablePlotlyViewer {...props} output_ref={maybe_output_ref} others={maybe_others}/>
      else if (type === 'audio' || type.startsWith('audio/'))
        shown = <LoadableAudioViewer {...props} output_ref={maybe_output_ref}/>
      else if (type.startsWith('video'))
        shown = <LoadableVideoViewer {...props} type={type} output_ref={maybe_output_ref}/>
      else if (type.startsWith('image'))
        shown = <LoadableImageViewer {...props} type={type} output_ref={maybe_output_ref} others={others}/>
      else if (type === 'text' || type === 'text/plain')
        shown = <LoadableTextViewer {...props} type="text/plain" output_ref={output_ref}/>
      else if (type === 'text/html')
        shown = <LoadableHtmlViewer {...props} type={type} output_ref={maybe_output_ref}/>
      else if (type.startsWith('flame'))  // flame/json, flame/folded...: the viewer reads the content
        shown = <LoadableFlameGraphViewer {...props} type={type} output_ref={maybe_output_ref}/>
      else if (type === 'junit/xml')
        shown = <LoadableJunitViewer {...props} type={type} output_ref={maybe_output_ref}/>
      else if (type === 'benchmarks' || type.startsWith('benchmarks/'))
        shown = <LoadableBenchmarksViewer {...props} format={type.split('/')[1]} output_ref={maybe_output_ref}/>
      else if (type === 'transcript' || type.startsWith('transcript/'))  // conversations with LLMs: Inspect logs, chat messages
        shown = <LoadableTranscriptViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === 'recording' || type.startsWith('recording/'))  // recording/mcap, recording/rrd
        shown = <LoadableRecordingViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === 'events')
        shown = <LoadableEventsViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === 'series')
        shown = <LoadableSeriesViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === 'field')
        shown = <LoadableFieldViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === 'csv' || type === 'text/csv')
        shown = <LoadableCsvViewer {...props} output_ref={maybe_output_ref} others={maybe_others}/>
      else if (type === 'binary')
        shown = <LoadableBinaryViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === 'media')
        shown = <LoadableLoggedMedia {...props} output_ref={maybe_output_ref}/>
      else if (type === 'files/bit-accuracy')
        shown = <LoadableBitAccuracyViewer {...props} type={type} output_ref={output_ref}/>
      else shown = <p>
        No viewer for the type <code>{type}</code>. <a href={`${docs_root}docs/visualizations`} target="_blank" rel="noopener noreferrer">See the supported types</a>
      </p>;
    } else {
      const { path='' } = props_;
      if (path.endsWith('plotly.json') || path.endsWith('plotly.html')) {
        shown = <LoadablePlotlyViewer {...props} type={type} output_ref={maybe_output_ref} others={maybe_others}/>
      } else if (/\.(pcd|ply|las)$/i.test(path)) {
        shown = <LoadablePointCloudViewer {...props} output_ref={maybe_output_ref}/>
      } else if (is_trajectory(path)) {
        shown = <LoadableSlamViewer {...props} output_ref={maybe_output_ref} fallback_to_text/>
      } else if (is_volume(path)) {
        shown = <LoadableVolumeViewer {...props} output_ref={maybe_output_ref} fallback_to_text={is_maybe_volume(path)}/>
      } else if (is_field(path)) {
        shown = <LoadableFieldViewer {...props} output_ref={maybe_output_ref} fallback_to_text={is_maybe_field(path)}/>
      } else if (is_flame_graph(path)) {
        shown = <LoadableFlameGraphViewer {...props} type={type} output_ref={maybe_output_ref}/>
      } else if (is_test_report(path) || is_allure_result(path)) {
        shown = <LoadableJunitViewer {...props} type={type} output_ref={maybe_output_ref}/>
      } else if (is_benchmarks(path)) {
        shown = <LoadableBenchmarksViewer {...props} output_ref={maybe_output_ref} fallback_to_text/>
      } else if (is_transcript(path)) {
        shown = <LoadableTranscriptViewer {...props} output_ref={maybe_output_ref} fallback_to_text/>
      } else if (is_recording(path)) {
        shown = <LoadableRecordingViewer {...props} output_ref={maybe_output_ref}/>
      } else if (is_events(path)) {
        shown = <LoadableEventsViewer {...props} output_ref={maybe_output_ref} fallback_to_text/>
      } else if (is_series(path)) {
        shown = <LoadableSeriesViewer {...props} output_ref={maybe_output_ref} fallback_to_text/>
      } else if (is_csv(path)) {
        shown = <LoadableCsvViewer {...props} output_ref={maybe_output_ref} others={maybe_others} fallback_to_text/>
      } else if (path.endsWith('html')) {
        shown = <LoadableHtmlViewer {...props} type={type} output_ref={maybe_output_ref}/>
      } else if (is_audio(path)) {
        shown = <LoadableAudioViewer {...props} output_ref={maybe_output_ref}/>
      } else if (/\.(mp4|m4v|mov|webm|mkv|ogv|webp|gif)$/i.test(path)) {
        shown = <LoadableVideoViewer {...props} type={type} output_ref={maybe_output_ref}/>
      } else if (is_binary(path) || !is_surely_text(path)) {
        // names we don't know: its first bytes say whether it's text
        shown = <LoadableBinaryViewer {...props} output_ref={maybe_output_ref} fallback_to_text/>
      } else {
        shown = <LoadableTextViewer {...props} type={type} output_ref={output_ref}/>
      }
    }
  if (!type && is_maybe_spice(props_.path))
    shown = <LoadableRawViewer {...props} output_ref={maybe_output_ref} others={maybe_others} other={shown}/>;
  if (!type && is_tiff(props_.path))
    shown = <LoadableTiffViewer {...props} output_ref={maybe_output_ref} other={shown}/>;
  // a viewer that crashes, e.g. on a file it doesn't expect, doesn't take the run's card or the page with it.
  // It renders again when it shows another file.
  return (
    <ErrorBoundary name="viewer" resetKeys={[props_.path, props_.path_ref, output_ref?.id, props_.output_new?.id]} fallback={fallback => <ViewerErrorFallback {...fallback} path={props_.path}/>}>
      <Suspense fallback={<LoadingRoom {...props_}/>}>
        {shown}
      </Suspense>
    </ErrorBoundary>
  );
}


export { OutputViewer };