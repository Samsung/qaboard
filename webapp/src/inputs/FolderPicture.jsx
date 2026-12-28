// The picture of a folder input on its tile, with what the folder is ("240 frames", "4 cameras"). Moving the pointer
// across it goes through a few of its frames (the server's choice, at most 9), loaded once the pointer stays a moment,
// one after the other, and only while it's there: scrolling past loads nothing. It is the pointer's only: clicks,
// drags and keys go to the tile, and touch keeps scrolling the page.
import { useEffect, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Icon } from '@blueprintjs/core';

import { folder_header, parse_folder, folder_words, frame_at, next_to_load } from './folders';
import styles from './FolderPicture.module.css';

// before the frames load: people cross tiles on their way to another
const dwell_ms = 120;

// What the input is, if it's a folder: a header of its thumbnail, that <img> doesn't give. Asked once it's loaded, so it's
// in the browser's cache: no request. `enabled`: false for the inputs that are files by their name.
export const useFolder = (url, enabled) => useQuery({
  queryKey: ['input-folder', url],
  queryFn: async ({ signal }) => {
    const response = await fetch(url, { credentials: 'same-origin', cache: 'force-cache', signal });
    return parse_folder(response.headers?.get?.(folder_header));
  },
  enabled,
  staleTime: Infinity,
  retry: false,
}).data ?? null;

// The frames that loaded, the one shown (null: none, the folder's picture), and the handlers of the element to go across
const useFrames = (n, url_of) => {
  const [pointed, setPointed] = useState(null);
  const [active, setActive] = useState(false);
  const [done, setDone] = useState(() => new Map());
  const [shown, setShown] = useState(null);
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);

  // the frame pointed at, then the others, the closest first
  const wanted = !active || pointed === null ? null : !done.has(pointed) ? pointed : next_to_load(pointed, n, done);
  const url = wanted === null ? null : url_of(wanted);
  useEffect(() => {
    if (url === null) return undefined;
    let alive = true;
    const image = new Image();
    const end = ok => () => alive && setDone(done => new Map(done).set(wanted, ok));
    image.addEventListener('load', end(true));
    image.addEventListener('error', end(false));
    image.src = url;
    return () => { alive = false; };
  }, [url, wanted]);

  // the last one that loaded stays until the one pointed at does
  if (active && pointed !== null && done.get(pointed) && shown !== pointed) setShown(pointed);

  const point = event => {
    const { left, width } = event.currentTarget.getBoundingClientRect();
    setPointed(frame_at(event.clientX, left, width, n));
  };
  const leave = () => {
    clearTimeout(timer.current);
    setActive(false);
    setPointed(null);
    setShown(null);
  };
  return {
    shown,
    handlers: n < 2 ? {} : {
      onPointerEnter: event => {
        if (event.pointerType === 'touch') return;
        point(event);
        clearTimeout(timer.current);
        timer.current = setTimeout(() => setActive(true), dwell_ms);
      },
      onPointerMove: event => {
        if (event.pointerType !== 'touch') point(event);
      },
      onPointerLeave: leave,
      onPointerCancel: leave,
    },
  };
};

// `url`: the input's picture, `children`: its <img>. `folder`: null for a file, or until we know. `badge_id`: for the
// tile's description
const FolderPicture = ({ url, folder, badge_id, children }) => {
  const frames = folder?.frames ?? [];
  const frame_url = i => `${url}&frame=${i}`;
  const { shown, handlers } = useFrames(frames.length, frame_url);
  const label = folder_words(folder);
  // no tooltip (the tile's: its path) over the frames people go through
  return <span
    className={styles.picture} data-folder={folder?.kind} data-scrubbing={shown !== null || undefined}
    title={frames.length > 1 ? '' : undefined} {...handlers}
  >
    {children}
    {shown !== null && <img className={styles.frame} src={frame_url(shown)} alt="" draggable={false} data-frame={shown}/>}
    {shown !== null && <span className={styles.marks} aria-hidden="true">
      {frames.map((name, i) => <i key={`${i}-${name}`} data-shown={i === shown || undefined}/>)}
    </span>}
    {label && <span className={styles.badge} id={badge_id}>
      <Icon icon="folder-close" size={11} aria-hidden="true"/>
      <span>{shown !== null ? frames[shown] : label}</span>
    </span>}
  </span>;
};

export default FolderPicture;
