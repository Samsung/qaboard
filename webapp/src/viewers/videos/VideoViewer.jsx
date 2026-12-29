// The video viewer in QA-Board: compares a video of a run with the same video of its reference run, or with another
// video of the run (its input, another stage...), picked like the image viewer's (../images/compareWith.js).
// It maps runs and their files to VideoCompare's props, with what the server reads from the files
// (backend/backend/api/video.py): what's in them, the decoded values of the pixels, and where the videos differ.
import { useQuery, useQueryClient } from '@tanstack/react-query';

import { errorMessage, http, isAbort } from '../../api/http';
import { colorAt } from '../../image-viewer/colormaps';
import { useInputBuckets, useServerReadsFolders, useUser } from '../../hooks/server';
import { useLabels, usePage } from '../../comparison/useComparison';
import { at_most } from '../../utils/atMost';
import { is_same_data } from '../../utils/sameData';
import { file_url, run_file_url } from '../../utils/paths';
import { candidatesGroup, COMPARE_SCOPES, comparedFor, compareCandidates, INPUT, inputChoice, isVideoFile, notReadCandidate, useComparedStore, useNewPageKey } from '../images/compareWith';
import { presetRegions } from '../images/regionProviders';
import { place_on_image } from '../images/regionPlacement';
import { frame_moment_of } from '../moment';
import { usePutAway } from '../putAway';
import { useTimedAnnotations } from '../timedAnnotations';
import { run_view } from '../runView';
import '../images/image-viewer-theme.css';
import { describeWhen } from './loops';
import { frameNumber, numberingOf } from './numbering';
import { VideoCompare } from './VideoCompare';

const is_animated_image = path => /\.(webp|gif)$/i.test(path);

// The server reads and compares the videos for logged-in users only
const SIGN_IN = {
  info: "Sign in (in the sidebar) to see what's in the files, and to number the frames like the files do",
  values: 'Sign in (in the sidebar) to read the decoded values of the frames',
  compare: 'Sign in (in the sidebar) to compare the decoded frames of the videos',
};

// The other videos to compare with: the run's input (a file under /s/, in its own folder), then the run's other videos,
// the likeliest first. Each is a folder's URL and a path in it, like a run's file.
// When QA-Board can't read the input (on the machines that run only, a bucket that isn't connected), the menu says so.
const otherVideos = ({ output_new, path, manifests, reads_folders, buckets, labels }) => {
  const { input, not_read } = inputChoice(output_new, null, isVideoFile, { reads_folders, buckets });
  const own_input = !input ? notReadCandidate(not_read) : [{
    id: INPUT,
    label: 'input',
    group: 'Suggested',
    detail: `The run's input: ${input.name}`,
    title: input.file,
    dir: input.dir_url,
    path: input.name,
  }];
  if (output_new.deleted || !output_new.output_dir_url) return own_input;
  return [...own_input, ...compareCandidates(path, manifests?.new, null, isVideoFile).map(({ path: other, suggested, reason }) => ({
    id: other,
    label: other,
    source: { id: 'new', label: labels.new, color: labels.colors.new.hex, textColor: labels.colors.new.text },
    group: candidatesGroup(suggested, labels.new),
    detail: reason,
    dir: output_new.output_dir_url,
    path: other,
    size: manifests.new[other]?.st_size,
  }))];
};

const infoQuery = file => ({
  queryKey: ['video-info', file],
  queryFn: async ({ signal }) => (await http.get('/api/v1/output/video/info', { params: { video_url: file }, signal })).data,
  // until the file changes, and it's in the key with the run's directory
  staleTime: Infinity,
  retry: false,
});

// The decoded values of a frame, by tiles of 64x64
const TYPED_ARRAYS = { uint8: Uint8Array, uint16: Uint16Array, int16: Int16Array, uint32: Uint32Array, float32: Float32Array, float64: Float64Array };
const getPixels = async (frame, { x, y, w, h }, { signal }) => {
  const { data, headers } = await http.get('/api/v1/output/video/pixels', {
    params: { video_url: frame.file, frame: frame.frame, x, y, w, h, format: 'binary' },
    responseType: 'arraybuffer',
    signal,
  });
  const [height, width, channels = 1] = headers.get('X-Pixels-Shape').split(',').map(Number);
  const TypedArray = TYPED_ARRAYS[headers.get('X-Pixels-Dtype')] ?? Float64Array;
  return { data: new TypedArray(data), width, height, channels, mode: headers.get('X-Pixels-Mode') ?? undefined };
};

// Where the videos differ, as the image viewer's regions: colored from small (yellow) to large (black)
const percent = value => `${(100 * value).toFixed(value < 0.1 ? 1 : 0)}%`;
// name: on the videos. label: in the list, it also says when. Not "Δ 24%": next to frames, people read it as a time
const toRegion = (region, i, when) => {
  const [red, green, blue] = colorAt('inferno', 1 - Math.max(0, Math.min(1, region.diff ?? 1)));
  const name = `#${i + 1} · diff ${percent(region.value)}`;
  return { ...region, name, label: when ? `${name} · ${when}` : name, color: `rgb(${red}, ${green}, ${blue})` };
};

const summarize = (data, numbering) => {
  const frames = data.frames ?? [];
  const differing = frames.filter(f => f.max > 0).length;
  const worst = frames.reduce((best, f, i) => f.value > (frames[best]?.value ?? -1) ? i : best, 0);
  const summary = differing === 0
    ? `Identical decoded frames${data.complete ? '' : ' (so far)'}`
    : `Differ in ${differing} of ${frames.length} frames · most at frame ${frameNumber(worst, numbering)} (by ${frames[worst].max}${frames[worst].psnr ? `, PSNR ${frames[worst].psnr.toFixed(1)} dB` : ''})`;
  return {
    summary: data.complete ? summary : `${summary} · ${data.reason}`,
    summaryTitle: 'The decoded frames, compared by the server, each with the frame of the reference shown at the same time. By how much: the largest difference of a value (Y′, Cb, Cr…). Hover the timeline for each frame, n / N go from one difference to the next.',
  };
};

const VideoViewer = ({
  output_new,
  output_ref,
  path,
  path_ref,
  manifests,
  poster = 'poster.jpg',
  fps,
  // how the frames are numbered, when runs don't say it themselves (numbering.js)
  first_frame,
  frame_step,
  // where people clicked on a plot of the run (../moment.js)
  moment,
  style,
  fullscreen,
  // what to call the new and reference videos (useLabels)
  labels: labels_,
}) => {
  const labels = useLabels(labels_);
  const put_away = usePutAway();
  const queryClient = useQueryClient();
  const signed_in = useUser().is_logged;
  const path_reference = path_ref ?? path;
  const animation = is_animated_image(path);
  const project = usePage()?.project;
  const annotations = useTimedAnnotations(output_new, project, { boxes: true, enabled: !animation });
  const same = !!output_ref && is_same_data(path, manifests?.new?.[path], manifests?.reference?.[path_reference]);
  const with_reference = !!output_ref && !same;
  const file_new = run_file_url(output_new, path);

  // What it's compared with: the reference, or another video picked in the "vs" menu, the same for every run of the
  // page (or for this run only), like the image viewer's
  const reads_folders = useServerReadsFolders();
  const input_buckets = useInputBuckets(project, output_new?.test_input_database);
  const others = animation ? [] : otherVideos({ output_new, path, manifests, reads_folders, buckets: input_buckets, labels });
  const compared_entry = useComparedStore(state => state.by_path[path]);
  const compared_page = useNewPageKey();
  const { compared, alone } = comparedFor(compared_entry, output_new.id, compared_page);
  const setCompared = useComparedStore(state => state.set);
  const compare_scope = useComparedStore(state => state.scope);
  const setCompareScope = useComparedStore(state => state.setScope);
  const other = others.find(candidate => candidate.id === compared) ?? null;
  // the pair compared: new, and the reference's file or the other video's
  const comparing = with_reference || !!other;
  const pair_ref = other ? { output_dir_url: other.dir } : output_ref;
  const path_compared = other ? other.path : path_reference;
  const file_ref = comparing ? run_file_url(pair_ref, path_compared) : null;
  const same_as_other = !!other && other.id !== INPUT && is_same_data(path, manifests?.new?.[path], manifests?.new?.[other.path]);

  // The run says it, else the project. Another video of the run is numbered like this one, unless one of them says otherwise
  const from_project = { first_frame, frame_step };
  const numbering_of = (output, file, by_default) => numberingOf(file, [run_view(output).videos, from_project, by_default && { first_frame: by_default.first, frame_step: by_default.step }]);
  const numbering = numbering_of(output_new, path);

  const query_new = useQuery({ ...infoQuery(file_new), enabled: signed_in && !animation });
  const query_ref = useQuery({ ...infoQuery(file_ref), enabled: signed_in && !animation && comparing });
  const info_error = [query_new, query_ref].map(q => q.error && !isAbort(q.error) ? errorMessage(q.error) : null).find(Boolean);
  // the server can decode them
  const decodable = signed_in && !!query_new.data?.times;

  const video = {
    url: run_file_url(output_new, path),
    label: labels.new,
    color: labels.colors.new.hex,
    textColor: labels.colors.new.text,
    file: file_new,
    info: query_new.data,
    size: manifests?.new?.[path]?.st_size,
    numbering,
  };
  const reference = with_reference ? {
    url: run_file_url(output_ref, path_reference),
    label: labels.reference,
    color: labels.colors.reference.hex,
    textColor: labels.colors.reference.text,
    file: run_file_url(output_ref, path_reference),
    info: other ? undefined : query_ref.data,
    size: manifests?.reference?.[path_reference]?.st_size,
    numbering: numbering_of(output_ref, path_reference),
  } : null;
  const compare_with = others.map(candidate => ({
    id: candidate.id,
    label: candidate.label,
    source: candidate.source,
    group: candidate.group,
    detail: candidate.detail,
    title: candidate.title,
    ...(candidate.unavailable ? { unavailable: true } : {}),
    video: candidate.unavailable ? undefined : {
      url: file_url(candidate.dir, candidate.path),
      file: file_url(candidate.dir, candidate.path),
      info: candidate === other ? query_ref.data : undefined,
      size: candidate.size,
      numbering: candidate.id === INPUT ? numbering : numbering_of(output_new, candidate.path, numbering),
    },
  }));

  // Where they differ: the server compares the decoded frames, on demand
  const diff_query = {
    queryKey: ['video-diff', file_new, file_ref],
    queryFn: async ({ signal }) => (await http.post('/api/v1/output/video/diff', {
      output_dir_url_new: output_new.output_dir_url,
      output_dir_url_ref: pair_ref.output_dir_url,
      path,
      path_ref: path_compared,
      count: 20,
    }, { signal })).data,
    staleTime: Infinity,
    gcTime: 60 * 60 * 1000,
    retry: false,
  };
  const diff = useQuery({ ...diff_query, enabled: false });
  const load = signed_in ? () => queryClient.fetchQuery(diff_query).catch(() => {}) : undefined;
  const diff_error = !signed_in ? SIGN_IN.compare : diff.error && !isAbort(diff.error) ? errorMessage(diff.error) : undefined;
  const data = diff.data;
  const frame_times = data?.frames?.map(frame => frame.time);
  const differences = comparing && !animation ? {
    frames: data?.frames,
    loading: diff.fetchStatus === 'fetching',
    error: diff_error,
    load,
    ...(data ? summarize(data, numbering) : {}),
  } : null;
  const search = {
    loading: diff.fetchStatus === 'fetching',
    error: diff_error,
    load,
    empty: 'No difference found',
  };
  const region_sets = [];
  const presets = place_on_image(presetRegions(output_new), output_new);
  if (presets.length) region_sets.push({ id: 'presets', label: 'Presets', description: "The regions of the input's metadata (roi), and of the configurations", regions: presets });
  if (comparing && !animation) {
    region_sets.push({
      ...search,
      id: 'auto-video',
      label: 'Differences, whole video',
      description: 'Where and when the videos differ most: the server compares every decoded frame (Y′, Cb, Cr…). For each region: its largest difference, then the frames around it that differ at least half as much.',
      regions: data?.regions?.map((region, i) => toRegion(region, i, describeWhen(region, frame_times, numbering))),
    });
    region_sets.push({
      ...search,
      id: 'auto-frame',
      label: 'Differences, this frame',
      description: 'Where the decoded frame shown differs most from the reference\'s: it follows the frame',
      perFrame: true,
      regions: data?.frames ? [] : undefined,
      regionsAt: frame => data?.frames?.[frame]?.regions?.map((region, i) => toRegion(region, i)) ?? (data ? [] : null),
    });
  }

  return <VideoCompare
    className="qaboard-image-viewer qaboard-video-viewer"
    style={{ width: fullscreen ? '100%' : at_most(style?.width), maxWidth: '100%' }}
    paused={put_away}
    video={video}
    reference={reference}
    same={same && output_ref?.id !== output_new.id}
    compareWith={compare_with}
    compared={compared}
    onComparedChange={value => setCompared(path, output_new.id, value, compared_page)}
    compareScopes={COMPARE_SCOPES}
    compareScope={compare_scope}
    onCompareScopeChange={setCompareScope}
    comparedNote={alone ? 'this run' : undefined}
    notice={same_as_other ? <span className="qiv-chip video-same" title={`${path} and ${other.path} have the same hash`}>same data as {other.path.split('/').pop()}</span> : undefined}
    fps={fps}
    editableRegions={annotations}
    goTo={frame_moment_of(moment, output_new)}
    poster={manifests?.new?.[poster] ? run_file_url(output_new, poster) : undefined}
    posterReference={with_reference && !other && manifests?.reference?.[poster] ? run_file_url(output_ref, poster) : undefined}
    getPixels={decodable ? getPixels : undefined}
    decodedUnavailable={signed_in ? undefined : SIGN_IN.values}
    differences={differences}
    regionSets={region_sets}
    infoLoading={query_new.isLoading || (comparing && query_ref.isLoading)}
    infoError={info_error}
    infoUnavailable={signed_in ? undefined : SIGN_IN.info}
    maxHeight={height => height - (fullscreen ? 130 : 300)}
    // many viewers on a page: their tools show on hover, like the image viewer's
    quietToolbar
    animation={animation}
  />;
};

export default VideoViewer;
