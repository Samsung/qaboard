// A grid of inputs' thumbnails, with their names: the Inputs page and collections' pages.
// Only the rows near the screen are rendered (TanStack Virtual), pages of inputs load as users scroll.
// Selecting: click, ctrl/cmd+click, shift+click (src/inputs/gridSelection.js), the checkbox on each tile,
// the keyboard (arrows move, shift+arrows extend, space toggles, ctrl/cmd+A all, Esc none). Enter, a double-click or the
// button that shows on each tile under the pointer opens.
// Thumbnails the server can't make say why on their tile, and above the grid when it's the server's setup (a folder
// it doesn't read, files it doesn't find...): ThumbnailNotice, with what to do.
import { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { useWindowVirtualizer } from "@tanstack/react-virtual";
import styled from "styled-components";
import { Button, Checkbox, Classes, Colors, Icon, Intent, Tag } from "@blueprintjs/core";

import { Link } from "../routing/router";
import { useUser, useSiteConfig, useSharedPaths } from "../hooks/server";
import { click_selection, toggle_selection, select_all, move_focus, empty_selection, item_key } from "./gridSelection";
import { interval_words, is_box, is_interval, labels_text, region_label } from "../utils/runArea";
import { input_name, thumbnail_url, full_path, in_repository, file_kind } from "./api";
import { folder_words, folder_details } from "./folders";
import FolderPicture, { useFolder } from "./FolderPicture";
import { Callout } from "../components/headings";


const min_tile = 168;
const gap = 12;
// the name and a line of details under each thumbnail
const caption_height = 44;

// How many columns fit, and how tall rows are
export const grid_layout = width => {
  const usable = width > 0 ? width : 4 * (min_tile + gap);
  const columns = Math.max(1, Math.floor((usable + gap) / (min_tile + gap)));
  const tile = (usable - gap * (columns - 1)) / columns;
  return { columns, tile, row_height: Math.round(tile * 0.75) + caption_height + gap };
};

const Grid = styled.div`
  position: relative;
  outline: none;

  .qa-input-row {
    position: absolute;
    left: 0;
    right: 0;
    display: grid;
    gap: ${gap}px;
  }
  .qa-input-tile {
    position: relative;
    display: flex;
    flex-direction: column;
    min-width: 0;
    border-radius: 4px;
    background: var(--qa-tile-background, ${Colors.WHITE});
    box-shadow: 0 0 0 1px rgba(17, 20, 24, 0.12), 0 1px 1px rgba(17, 20, 24, 0.08);
    cursor: pointer;
    user-select: none;
    outline: none;
    transition: box-shadow 100ms ease-out;
  }
  .${Classes.DARK} & .qa-input-tile, &.${Classes.DARK} .qa-input-tile {
    --qa-tile-background: ${Colors.DARK_GRAY3};
    box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.12);
  }
  .qa-input-tile:hover {
    box-shadow: 0 0 0 1px rgba(45, 114, 210, 0.6), 0 2px 6px rgba(17, 20, 24, 0.15);
  }
  .qa-input-tile:focus-visible {
    box-shadow: 0 0 0 2px ${Colors.BLUE3}, 0 2px 6px rgba(17, 20, 24, 0.2);
  }
  .qa-input-tile[aria-selected="true"] {
    box-shadow: 0 0 0 2px ${Colors.BLUE3};
    background: rgba(45, 114, 210, 0.1);
  }
  /* a folder: the edges of the pictures under the first one */
  .qa-input-tile:has([data-folder]:not([data-folder="empty"]))::before,
  .qa-input-tile:has([data-folder]:not([data-folder="empty"]))::after {
    content: '';
    position: absolute;
    top: -3px;
    left: 5px;
    right: 5px;
    height: 2px;
    border-radius: 3px 3px 0 0;
    background: var(--qa-tile-edge, ${Colors.LIGHT_GRAY1});
    box-shadow: 0 0 0 1px rgba(17, 20, 24, 0.14);
    clip-path: inset(-1px -1px 0 -1px);
  }
  .qa-input-tile:has([data-folder]:not([data-folder="empty"]))::after {
    top: -6px;
    left: 10px;
    right: 10px;
    opacity: 0.7;
  }
  .${Classes.DARK} & .qa-input-tile, &.${Classes.DARK} .qa-input-tile {
    --qa-tile-edge: ${Colors.DARK_GRAY5};
  }
  .qa-input-tile.qa-removed {
    opacity: 0.45;
  }
  .qa-input-tile.qa-removed .qa-input-name {
    text-decoration: line-through;
  }
  .qa-input-thumb {
    position: relative;
    flex: none;
    border-radius: 4px 4px 0 0;
    overflow: hidden;
    background: repeating-conic-gradient(rgba(143, 153, 168, 0.18) 0 25%, transparent 0 50%) 0 0 / 16px 16px;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .qa-input-thumb img {
    width: 100%;
    height: 100%;
    object-fit: contain;
    display: block;
  }
  .qa-input-placeholder {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 4px;
    font-size: 12px;
  }
  .qa-input-pick {
    position: absolute;
    top: 6px;
    left: 6px;
    display: flex;
    padding: 4px;
    border-radius: 4px;
    background: rgba(255, 255, 255, 0.9);
    box-shadow: 0 0 0 1px rgba(17, 20, 24, 0.15);
    opacity: 0;
    transition: opacity 100ms;
  }
  .${Classes.DARK} & .qa-input-pick, &.${Classes.DARK} .qa-input-pick {
    background: rgba(28, 33, 39, 0.85);
    box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.2);
  }
  /* just the box, centered in its pad: Blueprint 6 leaves room for a label (padding, a negative margin, a gap) */
  .qa-input-pick .${Classes.CONTROL} {
    margin: 0;
    padding: 0;
    gap: 0;
    width: auto;
    min-height: 0;
    line-height: 0;
  }
  .qa-input-pick .${Classes.CONTROL} .${Classes.CONTROL_INDICATOR} {
    margin: 0;
  }
  .qa-input-tile:hover .qa-input-pick,
  .qa-input-tile:focus-within .qa-input-pick,
  .qa-input-tile[aria-selected="true"] .qa-input-pick,
  &.qa-has-selection .qa-input-pick {
    opacity: 1;
  }
  .qa-input-crop { display: block; width: 100%; height: 100%; }
  .qa-input-badge {
    position: absolute;
    bottom: 6px;
    right: 6px;
    max-width: calc(100% - 12px);
  }
  .qa-input-crop-label {
    max-width: 100%;
  }
  /* opens the input: under the pointer, or when the tile has the focus */
  .qa-input-open {
    position: absolute;
    top: 6px;
    right: 6px;
    opacity: 0;
    transition: opacity 100ms;
  }
  .qa-input-tile:hover .qa-input-open,
  .qa-input-tile:focus-within .qa-input-open {
    opacity: 1;
  }
  @media (hover: none) {
    .qa-input-open {
      opacity: 1;
    }
  }
  /* the inputs of the previous filters, while the next ones load */
  &.qa-grid-busy {
    opacity: 0.55;
    transition: opacity 150ms 150ms;
  }
  .qa-input-caption {
    display: flex;
    flex-direction: column;
    justify-content: center;
    min-width: 0;
    height: ${caption_height}px;
    padding: 0 8px;
    box-sizing: border-box;
  }
  .qa-input-name {
    font-family: var(--qa-font-mono, ui-monospace, SFMono-Regular, Menlo, monospace);
    font-size: 12px;
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .qa-input-meta {
    font-size: 12px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
`;

// Thumbnails that failed: try again? Yes when the server was busy (503: too many being made), overloaded or restarting
// (502, 504), or the network failed, and when asking again worked (it's in the browser's cache now). Not on 404s
// or 403s, which are in the browser's cache: asking again is free.
// {retry, reason, detail, error, status}: why there is no preview, in the server's words (`error`) when it said
export const thumbnail_retry = async (url, attempt, max_attempts = 4) => {
  if (attempt >= max_attempts) return { retry: false, reason: 'busy' };
  try {
    const response = await fetch(url, { credentials: 'same-origin' });
    if (response.ok || [502, 503, 504].includes(response.status)) return { retry: true };
    // not JSON (a proxy's page, an older server without the route): the status is all we know
    const body = await response.json().catch(() => ({}));
    return {
      retry: false,
      reason: body?.reason ?? (response.status === 403 ? 'forbidden' : 'unknown'),
      detail: body?.detail ?? null,
      ...(body?.is_folder === true ? { is_folder: true, ...(body.folder?.kind ? { folder: body.folder } : {}) } : {}),
      error: typeof body?.error === 'string' ? body.error : null,
      status: response.status,
    };
  } catch {
    return { retry: true };
  }
};

// A new URL to try again: browsers don't reload the same src
export const attempt_url = (url, attempt) => attempt > 0 ? `${url}${url.includes('?') ? '&' : '?'}attempt=${attempt}` : url;
// How long to wait before the attempt after this one
export const retry_delay_ms = attempt => 1000 * (attempt + 1);

// What the server says, in words: the placeholder's text and its tooltip
export const no_preview_reasons = {
  'not-listable': ['Folder not readable', 'QA-Board reads only its storage and its data folders: admins add this one in Admin → Storage → Data folders.'],
  not_a_file: ['Not a file path', 'Its database isn’t an absolute path, so the server can’t find the file.'],
  missing_file: ['File not found', 'The server can’t find this file: it was deleted or moved, or its folder isn’t mounted.'],
  no_thumbnail: ['No preview', 'The server has no decoder for this format: admins can add one.'],
  thumbnail_failed: ['Preview failed', 'The decoder of this format failed on this file: the server tries again in a few minutes.'],
  unreachable: ['Not on the server', 'The server doesn’t see this folder: it can’t make a preview.'],
  forbidden: ['Not allowed', 'You can’t read this file.'],
  input_not_found: ['Not visible here', 'No run of this project used this input, and none of its collections has it.'],
  busy: ['No preview yet', 'The server is busy making thumbnails: reload later.'],
};
// Where people don't open the server's folders, it reads none of their inputs (but its data folders): that's expected,
// and runs send previews instead (backend/inputs/previews.py). Then no reason about its folders, nor what to do
export const not_read_here = (problem, { shared_paths = true } = {}) => !shared_paths && ['not-listable', 'unreachable'].includes(problem?.reason);
// [the placeholder's text, its tooltip]: the server's words when it says
export const no_preview_words = (problem, { shared_paths = true } = {}) => {
  if (not_read_here(problem, { shared_paths })) return ['No preview', 'Runs send a preview when they use this input.'];
  const [text, why] = no_preview_reasons[problem?.reason] ?? ['No preview', problem?.status ? `The server answered HTTP ${problem.status}.` : 'The server can’t make a preview of this file.'];
  return [text, problem?.error ?? why];
};
// Who sees the notice above the grid, by reason. Most are about the server's setup: only admins can change it, and
// a warning about other people's files is noise for everyone else (the tiles still say why, in their tooltip).
// Files not found: anyone can "Check files" (it hides the deleted ones). Never: the input's own format, a busy
// server, folders the server doesn't see (expected: the list hides them, but in the viewer's home folder), and inputs
// of the repository (the server never reads them: their tiles say "in the repository").
const reasons_for_everyone = ['missing_file'];
const reasons_for_nobody = ['no_thumbnail', 'busy', 'unreachable', 'not_a_file'];
export const notice_shows = (reason, { admin = false, shared_paths = true } = {}) => !reasons_for_nobody.includes(reason)
  && !not_read_here({ reason }, { shared_paths }) && (admin || reasons_for_everyone.includes(reason));
const extension = path => /\.([A-Za-z0-9]+)$/.exec(path ?? '')?.[1];

// A thumbnail, or a placeholder that says why there is none (the server's reason).
// When the server is busy (503), it tries again a few times, a bit later each time.
// `project`: the one the input is seen from (the server checks it sees the input).
// `onProblem(input, problem)`: told why, {reason, detail, error, status}, when there is no preview.
// `about_folder`: for folder inputs, says what the folder is and goes through its frames (false where it's too small).
export const Thumbnail = ({ project, input, size = 256, alt = '', onProblem, about_folder = true, badge_id }) => {
  const shared_paths = useSharedPaths();
  const [failed, setFailed] = useState(null);
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const url = thumbnail_url(project, input, size);
  const folder = useFolder(attempt_url(url, attempt), about_folder && loaded && !file_kind(input?.path));
  const onError = async () => {
    const { retry, ...problem } = await thumbnail_retry(url, attempt);
    if (retry) {
      setTimeout(() => setAttempt(a => a + 1), retry_delay_ms(attempt));
    } else {
      setFailed(problem);
      onProblem?.(input, problem);
    }
  };
  if (failed) {
    const [text, why] = no_preview_words(failed, { shared_paths });
    const { reason } = failed;
    const not_read = not_read_here(failed, { shared_paths });
    const format = reason === 'no_thumbnail' && extension(input?.path);
    // files the viewer opens though there's no picture of them: what they are, not a problem
    if (reason === 'no_thumbnail' && failed.is_folder) {
      // frames without a decoder, files, nothing: what the folder is, all the same
      const { folder } = failed;
      const frames = !['files', 'empty', 'unreadable'].includes(folder?.kind) && folder?.format;
      return <span
        id={badge_id} className={`qa-input-placeholder ${Classes.TEXT_MUTED}`} data-reason={reason} data-kind="folder" data-folder={folder?.kind ?? 'files'}
        title={!folder ? 'A folder without images: open it to see its files.' : frames ? `${folder_details(folder)}. The server has no decoder for ${frames}: admins can add one.` : folder_details(folder)}
      >
        <Icon icon={folder?.kind === 'empty' ? 'folder-open' : 'folder-close'} size={20}/>
        {(folder && folder_words(folder)) ?? 'Folder'}{frames ? ` · ${frames}` : ''}
      </span>;
    }
    const kind = reason === 'no_thumbnail' && file_kind(input?.path);
    const kinds = {
      audio: ['music', 'Audio', 'Open it to listen to it, with its waveform and spectrogram.'],
      video: ['video', 'Video', 'Open it to play it.'],
      text: ['document', 'Text', 'Open it to read it.'],
    };
    if (kinds[kind]) {
      const [icon, label, hint] = kinds[kind];
      return <span className={`qa-input-placeholder ${Classes.TEXT_MUTED}`} title={hint} data-reason={reason} data-kind={kind}>
        <Icon icon={icon} size={20}/>
        {format ? `${label} · .${format}` : label}
      </span>;
    }
    return <span className={`qa-input-placeholder ${Classes.TEXT_MUTED}`} title={why} data-reason={reason}>
      <Icon icon={not_read ? 'media' : reason === 'not-listable' || reason === 'forbidden' ? 'lock' : reason === 'missing_file' ? 'search' : reason === 'unreachable' ? 'offline' : reason === 'thumbnail_failed' ? 'warning-sign' : 'media'} size={20}/>
      {format ? `No preview for .${format}` : text}
    </span>;
  }
  // the same element in both cases: a folder's picture doesn't load again once we know that it's one
  const image = <img src={attempt_url(url, attempt)} alt={alt} loading="lazy" decoding="async" draggable={false} onError={onError} onLoad={() => setLoaded(true)}/>;
  if (!about_folder) return image;
  return <FolderPicture url={url} folder={folder} badge_id={badge_id}>{image}</FolderPicture>;
};

// The server's setup, in words, when it didn't say (an older server, a proxy's error page)
const setup_problems = {
  thumbnail_failed: 'A thumbnail decoder failed on these files: out of memory on big images, corrupt files, or a bug in a site’s decoder (the backend’s logs have the error).',
  'not-listable': 'QA-Board reads only its storage and the data folders admins add (Admin → Storage → Data folders).',
  missing_file: 'The server can’t find these files: they were deleted or moved, or their folder isn’t mounted.',
  not_a_file: 'Their database isn’t an absolute path, so the server can’t find the files.',
  forbidden: 'You can’t read these files.',
  input_not_found: 'No run of this project used these inputs, and none of its collections has them.',
};
const problem_words = problem => problem.error
  ?? setup_problems[problem.reason]
  ?? `The server answered HTTP ${problem.status ?? '?'} without saying why: is the backend as recent as the web app, and does the proxy send /api/ to it?`;

// {reason: {count, problem, input}}: the thumbnails that failed, by why, most first, those `admin` or not sees
// (notice_shows). `problems`: input id => problem
export const summarize_problems = (problems, { admin = false, shared_paths = true } = {}) => {
  const by_reason = new Map();
  for (const { input, problem } of problems.values()) {
    if (!notice_shows(problem.reason, { admin, shared_paths })) continue;
    const key = `${problem.reason}:${problem.detail ?? ''}:${problem.status ?? ''}`;
    const entry = by_reason.get(key) ?? { count: 0, problem, input };
    entry.count++;
    by_reason.set(key, entry);
  }
  return [...by_reason.values()].sort((a, b) => b.count - a.count);
};

const plural_thumbnails = n => `${n.toLocaleString('en')} thumbnail${n === 1 ? '' : 's'}`;

// Above the grid, once thumbnails fail because of the server's setup: why, an example, and what to do. The tiles say it
// too, one by one, in a tooltip that nobody finds. `onCheckFiles`: when files aren't found, checks them all ("Check
// files" on the Inputs page): the deleted ones are then hidden.
export const ThumbnailNotice = ({ problems, onCheckFiles }) => {
  const user = useUser();
  const { docs_root = '/' } = useSiteConfig() ?? {};
  const shared_paths = useSharedPaths();
  const [dismissed, setDismissed] = useState(false);
  const summary = summarize_problems(problems, { admin: !!user?.is_admin, shared_paths });
  if (dismissed || summary.length === 0) return null;
  const [main, ...others] = summary;
  const total = summary.reduce((n, s) => n + s.count, 0);
  const { reason, detail } = main.problem;
  const about_folders = reason === 'not-listable' && detail !== 'server_folder';
  return <Callout
    intent={Intent.WARNING}
    icon={reason === 'not-listable' || reason === 'forbidden' ? 'lock' : 'media'}
    title="Thumbnails can’t be shown"
    role="status"
    style={{ position: 'relative', paddingRight: 36 }}
  >
    <p style={{ margin: '0 0 4px' }}>{problem_words(main.problem)}</p>
    <p className={Classes.TEXT_MUTED} style={{ margin: 0, wordBreak: 'break-all' }}>
      {plural_thumbnails(total)} so far{main.count < total ? `, ${main.count.toLocaleString('en')} for this reason` : ''}, e.g. <code>{full_path(main.input)}</code>
    </p>
    {others.length > 0 && <ul style={{ margin: '6px 0 0', paddingLeft: 18 }}>
      {others.map(o => <li key={`${o.problem.reason}:${o.problem.detail}:${o.problem.status}`}>
        {o.count.toLocaleString('en')} more: {problem_words(o.problem)} e.g. <code style={{ wordBreak: 'break-all' }}>{full_path(o.input)}</code>
      </li>)}
    </ul>}
    {reason === 'missing_file' && onCheckFiles && <p style={{ margin: '6px 0 0' }}>
      <Button variant="minimal" size="small" icon="search-template" text="Check files" onClick={onCheckFiles} style={{ verticalAlign: 'baseline' }}/>{' '}
      hides the inputs whose file is gone.
    </p>}
    {about_folders && <p style={{ margin: '6px 0 0' }}>
      {/* only admins see this one (notice_shows) */}
      <Link to="/admin/storage/locations">Open the data folders</Link> · 
      <a href={`${docs_root}docs/backend-admin/storage#data-folders`} target="_blank" rel="noopener noreferrer">How data folders work</a>
    </p>}
    <Button variant="minimal" size="small" icon="cross" aria-label="Hide this message" title="Hide" onClick={() => setDismissed(true)} style={{ position: 'absolute', top: 8, right: 8 }}/>
  </Callout>;
};

// A region of the input's image (a collection's member about a crop): the SVG viewBox that shows it over the input's
// thumbnail, drawn at the input's size (the thumbnail has its aspect ratio: no pixel of the preview is needed).
// null without the input's size, and for some time of an input, the whole picture.
export const crop_view = (region, input) => {
  const width = input?.image_width, height = input?.image_height;
  if (!region || !width || !height || !(region.w > 0) || !(region.h > 0)) return null;
  return { viewBox: `${region.x} ${region.y} ${region.w} ${region.h}`, width, height };
};
const region_words = region => [labels_text(region.annotation), [
  is_interval(region) && interval_words(region), is_box(region) && `x ${region.x}, y ${region.y}, ${region.w}×${region.h} px`,
].filter(Boolean).join(', ')].filter(Boolean).join(': ');

// The tile's image: the thumbnail, or for a crop the region of it (a bigger preview when the region is small). For some time of a
// sound or a video, the input's: its badge says when (crop_badge)
export const TileThumbnail = ({ project, input, onProblem, ...props }) => {
  const [failed, setFailed] = useState(false);
  // what's outside the region doesn't show, also where the tile's shape leaves room around it
  const clip = `qa-crop-${useId().replace(/[^A-Za-z0-9_-]/g, '')}`;
  const view = crop_view(input?.region, input);
  if (!input?.region || !view || failed) {
    const whole = <Thumbnail project={project} input={input} onProblem={onProblem} {...props}/>;
    return is_box(input?.region)
      ? <span className="qa-input-crop-unknown" title={`A region of the input (${region_words(input.region)}): ${failed ? 'its preview failed' : "the input's size isn't known yet"}, so the whole image is shown`}>{whole}</span>
      : whole;
  }
  const small = input.region.w / view.width < 0.5 || input.region.h / view.height < 0.5;
  return <svg className="qa-input-crop" viewBox={view.viewBox} preserveAspectRatio="xMidYMid meet" role="img" aria-label={`A region of the input: ${region_words(input.region)}`}>
    <title>{`A region of the input: ${region_words(input.region)}`}</title>
    <defs><clipPath id={clip}><rect x={input.region.x} y={input.region.y} width={input.region.w} height={input.region.h}/></clipPath></defs>
    <image href={thumbnail_url(project, input, small ? 1024 : 256)} x={0} y={0} width={view.width} height={view.height} preserveAspectRatio="none" clipPath={`url(#${clip})`} onError={() => setFailed(true)}/>
  </svg>;
};

// On the tiles of collections' members about a region of their input: the labels its annotation had when the collection was saved,
// else its time, or its size
export const region_name = region => labels_text(region.annotation) || (is_interval(region) ? interval_words(region) : `${region.w}×${region.h}`);
export const crop_badge = input => input?.region
  ? <Tag icon={is_interval(input.region) ? 'time' : 'widget'} className="qa-input-crop-label" title={`A region of the input: ${region_words(input.region)}`}>{region_name(input.region)}</Tag>
  : null;

// On the tiles of inputs whose file the server found missing (shown with ?missing=show|only)
export const missing_badge = input => input.file_missing_since
  ? <Tag minimal intent={Intent.WARNING} icon="search" title={`Its file was missing on ${new Date(input.file_missing_since).toLocaleDateString('en', { dateStyle: 'medium' })}`}>file missing</Tag>
  : null;

// "/data/captures/night/street/1.raw" => "night/street": the end of its folder says where an input is
const location_label = input => full_path(input).split('/').slice(0, -1).filter(Boolean).slice(-2).join('/');
// `folder: false`: without where it is (the page says it another way)
export const default_input_meta = (input, { folder = true } = {}) => [
  // relative paths: people don't guess they're in the project's repository
  in_repository(input) ? 'in the repository' : null,
  // inputs added before any run: `qa inputs add`
  input.runs === 0 ? 'no runs yet' : input.runs !== undefined && input.runs !== null ? `${input.runs} run${input.runs === 1 ? '' : 's'}` : null,
  folder ? location_label(input) : null,
].filter(Boolean).join(' · ');

// `count`: how many inputs (some may not be loaded yet), `item_at(index)`: an input, undefined until loaded.
// `loadMore`: asks for the next page, when rows near the end show. `removed`: ids shown as removed (edit mode).
// `project`: the one the inputs are seen from, for their thumbnails.
// `onHover(input)`: the pointer comes on a tile, it returns what to call when it leaves (preload.js).
// `onCheckFiles`: offered when thumbnails say files are missing (ThumbnailNotice).
export const InputGrid = ({
  count, item_at, loadMore, selection = empty_selection, onSelectionChange, onOpen, removed, badge, meta = default_input_meta,
  label = 'Inputs', selectable = true, project, busy = false, onCheckFiles, onHover,
}) => {
  // TanStack Virtual's API isn't compatible with the React Compiler's memoization
  "use no memo";
  const container = useRef(null);
  const grid_id = useId();
  const [width, setWidth] = useState(0);
  const [scroll_margin, setScrollMargin] = useState(0);
  const [focused, setFocused] = useState(0);
  // input id => {input, problem}: the thumbnails the server didn't make, for the notice above the grid. Tiles come and go
  // as users scroll: by id, each counts once
  const [problems, setProblems] = useState(() => new Map());
  const onProblem = (input, problem) => {
    // known: its file was found missing, and its tile says so (missing_badge)
    if (input.file_missing_since && problem.reason === 'missing_file') return;
    setProblems(previous => previous.has(input.id) ? previous : new Map(previous).set(input.id, { input, problem }));
  };
  // the tile to focus once it's rendered, after a keyboard move
  const pending_focus = useRef(null);

  useLayoutEffect(() => {
    const element = container.current;
    if (!element) return;
    const measure = () => setWidth(element.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  // on every render: what's above the grid can change size
  // oxlint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => {
    const top = container.current.getBoundingClientRect().top + window.scrollY;
    if (Math.abs(top - scroll_margin) > 1) setScrollMargin(top);
  });

  const { columns, tile, row_height } = grid_layout(width);
  const rows = Math.ceil(count / columns);
  // oxlint-disable-next-line react/incompatible-library -- the compiler doesn't memoize this component: fine, it renders the rows in view
  const virtualizer = useWindowVirtualizer({
    count: rows,
    estimateSize: () => row_height,
    overscan: 4,
    scrollMargin: scroll_margin,
  });
  const visible = virtualizer.getVirtualItems();
  const last_row = visible.at(-1)?.index ?? 0;
  useEffect(() => {
    // the inputs of the rows in view and a few more, before users get there (loaded or not: the pager knows)
    if (loadMore && count > 0) loadMore(Math.min(count - 1, (last_row + 3) * columns));
  }, [last_row, columns, count, loadMore]);
  useEffect(() => {
    virtualizer.measure();
  }, [row_height, virtualizer]);

  const focus_index = Math.min(focused, Math.max(0, count - 1));
  useEffect(() => {
    if (pending_focus.current === null) return;
    const element = container.current?.querySelector(`[data-index="${pending_focus.current}"]`);
    if (element) {
      element.focus({ preventScroll: false });
      pending_focus.current = null;
    }
  });
  const focusIndex = index => {
    setFocused(index);
    pending_focus.current = index;
    virtualizer.scrollToIndex(Math.floor(index / columns), { align: 'auto' });
  };

  const leave = useRef(null);
  const onLeave = () => { leave.current?.(); leave.current = null; };
  const change = next => onSelectionChange?.(next);
  const onClick = (event, index) => {
    setFocused(index);
    if (!selectable) return onOpen?.(index);
    change(click_selection(selection, index, item_at, { shift: event.shiftKey, toggle: event.ctrlKey || event.metaKey }));
  };
  const onKeyDown = event => {
    if (event.target.closest?.('input')) return;
    const index = focus_index;
    if (event.key === 'Enter') {
      event.preventDefault();
      return onOpen?.(index);
    }
    if (!selectable) {
      const next = move_focus(index, event.key, { count, columns });
      if (next !== null) {
        event.preventDefault();
        focusIndex(next);
      }
      return;
    }
    if (event.key === ' ') {
      event.preventDefault();
      return change(toggle_selection(selection, index, item_at));
    }
    if (event.key === 'Escape' && selection.selected.size > 0) {
      event.preventDefault();
      event.stopPropagation();
      return change(empty_selection);
    }
    if ((event.key === 'a' || event.key === 'A') && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      return change(select_all(count, item_at));
    }
    const next = move_focus(index, event.key, { count, columns });
    if (next === null) return;
    event.preventDefault();
    if (event.shiftKey) {
      const anchored = selection.anchor === null ? { ...selection, anchor: index } : selection;
      change(click_selection(anchored, next, item_at, { shift: true }));
    }
    focusIndex(next);
  };

  const has_selection = selection.selected.size > 0;
  return <>
    <ThumbnailNotice problems={problems} onCheckFiles={onCheckFiles}/>
    <Grid
      ref={container}
      role="grid"
      aria-label={label}
      aria-multiselectable={selectable || undefined}
      aria-rowcount={rows}
      aria-colcount={columns}
      className={[has_selection && 'qa-has-selection', busy && 'qa-grid-busy'].filter(Boolean).join(' ') || undefined}
      aria-busy={busy || undefined}
      style={{ height: virtualizer.getTotalSize() }}
      onKeyDown={onKeyDown}
    >
      {visible.map(row => <div
        key={row.key}
        role="row"
        aria-rowindex={row.index + 1}
        className="qa-input-row"
        style={{ top: row.start - scroll_margin, gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}
      >
        {Array.from({ length: columns }, (_, column) => {
          const index = row.index * columns + column;
          if (index >= count) return null;
          const input = item_at(index);
          if (!input) return <div key={`loading-${index}`} role="gridcell" aria-busy="true" aria-label="Loading" className="qa-input-tile">
            <div className={`qa-input-thumb ${Classes.SKELETON}`} style={{ height: Math.round(tile * 0.75) }}/>
            <div className="qa-input-caption"><span className={`qa-input-name ${Classes.SKELETON}`}>loading</span></div>
          </div>;
          const file_name = input_name(input);
          // three crops of an input have three names, like their runs. The badge shows it: the caption has little room
          const name = input.region ? `${file_name} · ${region_label(input.region)}` : file_name;
          const is_selected = selection.selected.has(item_key(input));
          const is_removed = removed?.has(item_key(input));
          const tile_badge = is_removed ? <Tag intent="danger">removed</Tag> : badge?.(input);
          // two crops of an input are two tiles
          const tile_id = `${grid_id}-${String(item_key(input)).replace(/[^\w-]/g, '-')}`;
          // the grid handles the keys (arrows, space, Enter): clicks are the pointer's way to do the same
          // oxlint-disable-next-line jsx-a11y/click-events-have-key-events
          return <div
            key={item_key(input)}
            role="gridcell"
            data-index={index}
            aria-colindex={column + 1}
            aria-selected={selectable ? is_selected : undefined}
            aria-label={`${name}${is_removed ? ', removed' : ''}${input.annotations > 0 ? `, ${input.annotations} annotation${input.annotations === 1 ? '' : 's'}` : ''}`}
            // the rest of what it shows: what a folder has, its runs and folder, and e.g. that its file is missing
            aria-describedby={`${tile_id}-folder ${tile_id}-meta${tile_badge && !is_removed ? ` ${tile_id}-badge` : ''}`}
            tabIndex={index === focus_index ? 0 : -1}
            className={`qa-input-tile${is_removed ? ' qa-removed' : ''}`}
            title={input.path}
            onClick={event => onClick(event, index)}
            onDoubleClick={() => onOpen?.(index)}
            onPointerEnter={onHover && (() => { leave.current = onHover(input); })}
            onPointerLeave={onHover && onLeave}
            onFocus={() => setFocused(index)}
          >
            <div className="qa-input-thumb" style={{ height: Math.round(tile * 0.75) }}>
              <TileThumbnail project={project} input={input} onProblem={onProblem} badge_id={`${tile_id}-folder`}/>
              {/* its clicks don't reach the tile: they add or remove it, like ctrl+click */}
              {/* oxlint-disable-next-line jsx-a11y/click-events-have-key-events, jsx-a11y/no-static-element-interactions -- only stops clicks, the checkbox inside is the control */}
              {selectable && <span className="qa-input-pick" onClick={event => event.stopPropagation()} onDoubleClick={event => event.stopPropagation()}>
                <Checkbox
                  checked={is_selected}
                  aria-label={`Select ${name}`}
                  tabIndex={-1}
                  onChange={() => {
                    setFocused(index);
                    change(toggle_selection(selection, index, item_at));
                  }}
                />
              </span>}
              {/* what a double-click does, for those who don't know of it. Not in the tab order: Enter opens the tile */}
            {!!onOpen && <Button
              className="qa-input-open" size="small" icon="maximize" tabIndex={-1}
              aria-label={`Open ${name}`} title="Open it full size (double-click, or Enter)"
              onClick={event => { event.stopPropagation(); setFocused(index); onOpen(index); }}
              onDoubleClick={event => event.stopPropagation()}
            />}
            {tile_badge && <span className="qa-input-badge" id={`${tile_id}-badge`}>{tile_badge}</span>}
            </div>
            <div className="qa-input-caption">
              <span className="qa-input-name">{file_name}</span>
              <span id={`${tile_id}-meta`} className={`qa-input-meta ${Classes.TEXT_MUTED}`} title={full_path(input)}>{meta(input)}</span>
            </div>
          </div>;
        })}
      </div>)}
    </Grid>
  </>;
};
