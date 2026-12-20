import React, { Suspense, useState } from "react";
import {
  Button,
} from "@blueprintjs/core";

import { useComparison, useSiteConfig } from "../hooks";
import { is_image } from "./images/utils"
import { is_series } from "./series/series"
import { is_flame_graph, is_test_report, is_allure_result, is_benchmarks, is_audio, is_transcript, is_recording, is_volume } from "./fileTypes"
import { ViewerLoading } from "./ViewerStates"
import { ErrorBoundary } from "../components/ErrorBoundary"
import { ViewerErrorFallback } from "../components/ErrorFallback"
import { loadable } from "../utils/loadable"

// Viewers are loaded on demand, and shown as soon as their code is there (lazy() would wait: see utils/loadable.tsx).
// Meanwhile, about their space: the card doesn't jump when they arrive.
const viewer = loader => loadable(loader, { fallback: props => <ViewerLoading height={props.style?.height}/> });



const LoadableTextViewer = viewer(() => import('./textViewer' /* webpackChunkName: "text-viewer" */));
const LoadableImageViewer = viewer(() => import('./images/QaboardImageViewer'));
const LoadableVideoViewer = viewer(() => import('./videos/VideoViewer' /* webpackChunkName: "video-viewer" */));
const LoadableHtmlViewer = viewer(() => import('./html' /* webpackChunkName: "html-viewer" */));
const LoadableBitAccuracyViewer = viewer(() => import('./bit_accuracy/bitAccuracyViewer' /* webpackChunkName: "bit-accuracy-viewer" */));
const LoadablePlotlyViewer = viewer(() => import('./plotly' /* webpackChunkName: "plotly-viewer" */));
const LoadableTofViewer = viewer(() => import('./tof/TofOutputCard' /* webpackChunkName: "tof-viewer" */));
const LoadablePointCloudViewer = viewer(() => import('./pointcloud/PointCloudViewer' /* webpackChunkName: "pointcloud-viewer" */));
// 3D volumes (NIfTI): slices of the new run's and the reference's, with label maps over them
const LoadableVolumeViewer = viewer(() => import('./volume/VolumeViewer'));
const LoadableSlamViewer = viewer(() => import('./slam/SlamOutputCard' /* webpackChunkName: "slam-viewer" */));
const LoadableFlameGraphViewer = viewer(() => import('./flame-graph' /* webpackChunkName: "flame-graph-viewer" */));
const LoadableJunitViewer = viewer(() => import('./junit/JunitViewer'));


// The viewers in their own folder (src/image-viewer, benchmarks, flamegraph, audio, transcript) are standalone components: the app only loads
// their adapters, lazily, and they import nothing from the app (viewers/__tests__/isolation.test.js)
const LoadableBenchmarksViewer = viewer(() => import('./benchmarks-viewer'));
const LoadableAudioViewer = viewer(() => import('./audio-viewer'));
const LoadableTranscriptViewer = viewer(() => import('./transcript-viewer'));
// Robotics recordings (MCAP, .rrd) in the Rerun viewer (WebAssembly, loaded when the card is on screen)
const LoadableRecordingViewer = viewer(() => import('./recording-viewer'));

// What runs logged while they ran, e.g. a training's loss per step: series.json (written by run.log() in Python, see
// qaboard/series.py), series.jsonl, train.series.json... Other names need `type: series`. Files picked by their name
// that aren't series files are shown as text.
const LoadableSeriesViewer = viewer(() => import('./series'));
// What runs logged at their steps besides numbers: images, audio, tables, histograms... (media.jsonl, qaboard/media.py)
const LoadableLoggedMedia = viewer(() => import('./media/LoggedMedia'));

// labels: what the viewers call the new and reference results, and their colors, by default those of the page
// (useComparison().labels): milestones' names, what users called them...
// others: the references shown together with the one compared, with their run and its files (see OutputCard). Only the
// image viewer shows them: the other viewers compare with the reference, and don't get them.
const OutputViewer = props_ => {
    const [image_viewer, setImageViewer] = useState('image')
    const { docs_root } = useSiteConfig();
    const comparison = useComparison();

    const { type, output_ref, others, ...props_rest } = props_;
    const props = { ...props_rest, labels: props_.labels ?? comparison?.labels };
    const maybe_output_ref = (props_.show_reference === undefined || props_.show_reference) ? output_ref : undefined;
    let shown;
    if (is_image(props_)) {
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
        shown = <LoadablePlotlyViewer {...props} output_ref={maybe_output_ref}/>
      else if (type === 'audio' || type.startsWith('audio/'))
        shown = <LoadableAudioViewer {...props} output_ref={maybe_output_ref}/>
      else if (type.startsWith('video'))
        shown = <LoadableVideoViewer {...props} type={type} output_ref={maybe_output_ref}/>
      else if (type.startsWith('image'))
        shown = <LoadableImageViewer {...props} type={type} output_ref={maybe_output_ref} others={others}/>
      else if (type === 'text/plain')
        shown = <LoadableTextViewer {...props} type={type} output_ref={output_ref}/>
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
      else if (type === 'series')
        shown = <LoadableSeriesViewer {...props} output_ref={maybe_output_ref}/>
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
        shown = <LoadablePlotlyViewer {...props} type={type} output_ref={maybe_output_ref}/>
      } else if (/\.(pcd|ply|las)$/i.test(path)) {
        shown = <LoadablePointCloudViewer {...props} output_ref={maybe_output_ref}/>
      } else if (is_volume(path)) {
        shown = <LoadableVolumeViewer {...props} output_ref={maybe_output_ref}/>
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
      } else if (is_series(path)) {
        shown = <LoadableSeriesViewer {...props} output_ref={maybe_output_ref} fallback_to_text/>
      } else if (path.endsWith('html')) {
        shown = <LoadableHtmlViewer {...props} type={type} output_ref={maybe_output_ref}/>
      } else if (is_audio(path)) {
        shown = <LoadableAudioViewer {...props} output_ref={maybe_output_ref}/>
      } else if (/\.(mp4|m4v|mov|webm|mkv|ogv|webp|gif)$/i.test(path)) {
        shown = <LoadableVideoViewer {...props} type={type} output_ref={maybe_output_ref}/>
      } else {
        shown = <LoadableTextViewer {...props} type={type} output_ref={output_ref}/>
      }
    }
  // a viewer that crashes, e.g. on a file it doesn't expect, doesn't take the run's card or the page with it.
  // It renders again when it shows another file.
  return (
    <ErrorBoundary name="viewer" resetKeys={[props_.path, props_.path_ref, output_ref?.id, props_.output_new?.id]} fallback={fallback => <ViewerErrorFallback {...fallback} path={props_.path}/>}>
      <Suspense fallback={<ViewerLoading height={props_.style?.height}/>}>
        {shown}
      </Suspense>
    </ErrorBoundary>
  );
}


export { OutputViewer };