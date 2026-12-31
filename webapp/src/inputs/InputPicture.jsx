// The picture of an input full screen (InputViewer.jsx): the image viewer on its file or its image server (pictures.js), or on the
// server's preview when neither shows it, and the viewers of runs' files for audio, video and text. A folder input shows its files one at a time.
import { Suspense, lazy, useCallback, useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Classes, Intent, SegmentedControl, Spinner, Tag } from "@blueprintjs/core";

import { inputQuery, input_name, thumbnail_url, is_browser_image, file_kind } from "./api";
import { input_pictures, may_be_served } from "./pictures";
import { PreviewTag } from "./PreviewTag";
import { is_preloaded, loadInputImage } from "./preload";
import { thumbnail_retry, attempt_url, retry_delay_ms, no_preview_words, not_read_here } from "./InputGrid";
import { ref } from '../publicIds';
import FolderFiles from "./FolderFiles";
import { NonIdealState } from "../components/states";
import { useSharedPaths, useSiteConfig } from "../hooks/server";

const InputImage = lazy(loadInputImage);
// the viewers of runs' files, standalone (webapp/CLAUDE.md): loaded when an input of their kind shows
const AudioViewer = lazy(() => import("../viewers/audio-viewer").then(module => ({ default: module.AudioUrlViewer })));
const VideoViewer = lazy(() => import("../viewers/videos/VideoUrlViewer"));
const TextViewer = lazy(() => import("../viewers/text"));

export const format_bytes = bytes => bytes < 1024 ? `${bytes} B` : bytes < 1024 ** 2 ? `${(bytes / 1024).toFixed(1)} KB` : `${(bytes / 1024 ** 2).toFixed(1)} MB`;

// Whether an image loads: 'loading', 'ok' or 'error'
const useImageStatus = url => {
  const [status, setStatus] = useState({ url: null, status: 'loading' });
  useEffect(() => {
    if (!url) return;
    let alive = true;
    const image = new Image();
    // like the image viewer asks for it: browsers ask the server or their disk again for the other mode
    image.crossOrigin = 'anonymous';
    const loaded = () => alive && setStatus({ url, status: 'ok' });
    const failed = () => alive && setStatus({ url, status: 'error' });
    image.addEventListener('load', loaded);
    image.addEventListener('error', failed);
    image.src = url;
    return () => {
      alive = false;
      image.removeEventListener('load', loaded);
      image.removeEventListener('error', failed);
    };
  }, [url]);
  return !url ? 'error' : status.url === url ? status.status : 'loading';
};

// Why there is no preview, in the server's words when it says (a folder it doesn't read, a file it doesn't find...).
// When it was only busy making other thumbnails (503), tries again a few times, a bit later each time, like the grid.
const NoPreview = ({ input, url, attempt, onRetry, refusal }) => {
  const shared_paths = useSharedPaths();
  const [problem, setProblem] = useState(null);
  useEffect(() => {
    let alive = true;
    let timer;
    thumbnail_retry(url, attempt).then(answer => {
      if (!alive) return;
      if (answer.retry) timer = setTimeout(onRetry, retry_delay_ms(attempt));
      else setProblem(answer);
    });
    return () => { alive = false; clearTimeout(timer); };
  }, [url, attempt, onRetry]);
  if (!problem) return <Spinner size={32} aria-label="Loading the image"/>;
  const about_format = problem.reason === 'no_thumbnail';
  const [title, why] = no_preview_words(problem, { shared_paths });
  return <NonIdealState
    className={Classes.DARK}
    icon={about_format || problem.reason === 'busy' || not_read_here(problem, { shared_paths }) ? 'media' : 'lock'}
    title={about_format ? 'No preview' : title}
    description={<>
      {refusal && <>The image server didn't show this file: {refusal.message}. </>}
      {about_format
        ? <>The server has no decoder for this file{input.path?.includes('.') ? ` (.${input.path.split('.').pop()})` : ''}. Admins can add one for this format.</>
        : why}
    </>}
  />;
};

// The images that come with it (a raw's .bmp or .png, by the site's sidecar rules): the viewer switches to them
export const image_sidecars = sidecars => (sidecars ?? []).filter(file => is_browser_image(file.name));
const the_input = '';

// Under the viewer's header, above its keys, with the video's own controls
const video_height = window_height => window_height - 220;

// Text files bigger than this open as a link: the text viewer loads all of it
const max_text_bytes = 5 * 1024 ** 2;

// A file the server serves (its file browser's URL), in the viewer of its kind: audio, video, text, image
// iiif: its image server's address, for the images browsers don't decode; onImageError: it doesn't show it
// editing: the viewer's props for the annotations (useAnnotationEditor)
const FileView = ({ name, url, size, iiif, onImageError, syncKey, editing }) => {
  const kind = iiif ? 'image' : file_kind(name);
  const link = <a href={url} target="_blank" rel="noopener noreferrer">Open the file</a>;
  if (kind === 'image') return <Suspense fallback={<Spinner size={32}/>}>
    <InputImage key={syncKey ?? url} syncKey={syncKey} image={{ ...(iiif ? { iiif } : { url }), label: name, href: url }} onImageError={iiif ? onImageError : undefined}/>
  </Suspense>;
  if (kind === 'audio') return <div className="qa-viewer-player">
    <Suspense fallback={<Spinner size={32}/>}>
      <AudioViewer key={url} src={url} name={name} height={160} {...editing}/>
    </Suspense>
  </div>;
  if (kind === 'video') return <div className="qa-viewer-player">
    <Suspense fallback={<Spinner size={32}/>}>
      <VideoViewer key={url} src={url} maxHeight={video_height} {...editing}/>
    </Suspense>
  </div>;
  if (kind === 'text' && !(size > max_text_bytes)) return <div className="qa-viewer-file qa-viewer-text">
    <Suspense fallback={<Spinner size={32}/>}>
      <TextViewer key={url} text_url_new={url} filename={name} alone max_lines={60} word_wrap/>
    </Suspense>
  </div>;
  return <NonIdealState
    className={Classes.DARK}
    icon="document"
    title={kind === 'text' ? 'Too big to show' : 'No viewer for this file'}
    description={<>{kind === 'text' ? `${format_bytes(size)}: the viewer shows text files up to ${format_bytes(max_text_bytes)}.` : `QA-Board opens images, audio, videos and text here.`} {link}</>}
  />;
};

// editing: the image viewer's props for the annotations (useAnnotationEditor), on the input itself only: a sidecar's
// pixels aren't the input's
export const InputPicture = ({ project, input, editing, onPicture }) => {
  const { data, isPending } = useQuery(inputQuery(project, ref(input)));
  if (data?.is_folder) return <FolderFiles project={project} input={input} data={data} FileView={FileView}/>;
  const kind = file_kind(input.path);
  if (kind && kind !== 'image') {
    if (isPending) return <Spinner size={32} aria-label="Loading"/>;
    if (data?.file_url) return <FileView name={input_name(input)} url={data.file_url} size={data.size} editing={editing}/>;
    // no file to open (in the repository, a folder the server doesn't read): the preview runs sent, if any
  }
  return <InputImageOrSidecars project={project} input={input} data={data} pending={isPending} editing={kind && kind !== 'image' ? undefined : editing} onPicture={onPicture}/>;
};

// QA-Board can't read the input's file at all (GET /inputs/<id> `not_read`: on the machines that run only, in a bucket
// that isn't connected, in the repository): said on the picture, which is at most a preview a run sent
const NotReadNotice = ({ not_read }) => <Tag minimal intent={Intent.WARNING} icon="offline" title={not_read.message}>
  {not_read.reason === 'bucket_not_connected' ? 'bucket not connected' : not_read.reason === 'bucket_refused' ? 'bucket not reached' : 'not the file'}: a preview sent by a run
</Tag>;

const InputImageOrSidecars = ({ project, input, data, pending, editing, onPicture }) => {
  const images = image_sidecars(data?.sidecars);
  const [shown, setShown] = useState(the_input);
  const sidecar = images.find(file => file.name === shown);
  const picture = sidecar
    ? <Suspense fallback={<Spinner size={32}/>}>
      <InputImage key={sidecar.url} syncKey={`input-${input.id}`} image={{ url: sidecar.url, label: sidecar.name, href: sidecar.url }}/>
    </Suspense>
    : <InputFile project={project} input={input} data={data} pending={pending} not_read={data?.not_read} editing={editing} onPicture={onPicture}/>;
  if (images.length === 0) return picture;
  return <div className="qa-viewer-pictures">
    <SegmentedControl
      size="small"
      aria-label="Image shown"
      className="qa-viewer-switcher"
      value={sidecar ? sidecar.name : the_input}
      onValueChange={setShown}
      options={[{ label: input_name(input), value: the_input }, ...images.map(file => ({ label: file.name, value: file.name }))]}
    />
    {picture}
  </div>;
};

// Before the viewer's code is there: the thumbnail, about where the viewer shows the image
const Opening = ({ placeholder: { url, width = 4, height = 3 } }) => <div className="qa-viewer-opening" role="status" aria-label="Loading the image">
  <img src={url} alt="" style={{ '--qa-aspect': width / height }} onError={event => { event.currentTarget.style.visibility = 'hidden'; }}/>
</div>;

// onPicture({preview, rendered}): whether the image shown is the server's preview, or an image server's, rather than the file
// (annotations are in the file's pixels: they're converted)
const InputFile = ({ project, input, data, pending, not_read, editing, onPicture }) => {
  const { image_servers } = useSiteConfig();
  const pictures = input_pictures({ project, input, data, image_servers });
  // the one shown: those before it failed
  const [index, setIndex] = useState(0);
  const { image, preview: is_preview, rendered = false } = pictures[Math.min(index, pictures.length - 1)];
  // where to read the file isn't known yet: not its preview meanwhile, when the image itself may come
  const waiting = pending && (!is_preview || may_be_served(input.path, image_servers));
  const use_preview = is_preview && !waiting;
  // why the image server didn't show it
  const [refusal, setRefusal] = useState(null);
  useEffect(() => {
    onPicture?.({ preview: use_preview, rendered });
    // oxlint-disable-next-line react/exhaustive-deps -- when it changes
  }, [use_preview, rendered]);
  const [attempt, setAttempt] = useState(0);
  const onRetry = useCallback(() => setAttempt(a => a + 1), []);
  // the largest the server makes
  const preview = use_preview ? attempt_url(image.url, attempt) : null;
  const preview_status = useImageStatus(preview);
  if (use_preview && preview_status === 'error') return not_read
    ? <NonIdealState className={Classes.DARK} icon="offline" title="QA-Board can’t read this input" description={not_read.message}/>
    : <NoPreview input={input} url={preview} attempt={attempt} onRetry={onRetry} refusal={refusal}/>;
  // the grid's thumbnail, that the browser has, or the server's preview: loaded ahead (preload.js), or when the image is slow
  const thumbnail = thumbnail_url(project, input), large = thumbnail_url(project, input, 1024);
  const placeholder = {
    ...(is_preloaded(large) ? { url: large } : { url: thumbnail, larger: use_preview ? undefined : large }),
    ...(input.image_width && input.image_height ? { width: input.image_width, height: input.image_height } : {}),
  };
  if (use_preview && preview_status === 'loading') return <Opening placeholder={placeholder}/>;
  return <Suspense fallback={<Opening placeholder={placeholder}/>}>
    <InputImage
      syncKey={`input-${input.id}`}
      image={waiting ? { loading: true, label: image.label, placeholder } : { ...image, ...(use_preview ? { url: preview } : {}), placeholder }}
      onImageError={use_preview ? undefined : error => {
        if (rendered) setRefusal(error);
        setIndex(index + 1);
      }}
      notice={use_preview && not_read ? <NotReadNotice not_read={not_read}/>
        : use_preview ? <PreviewTag refusal={refusal} more={input_size_text(input)}/> : undefined}
      editing={editing}
    />
  </Suspense>;
};

const input_size_text = input => input?.image_width && input?.image_height
  ? ` Annotations are in the input's own pixels, ${input.image_width}×${input.image_height}.`
  : '';
