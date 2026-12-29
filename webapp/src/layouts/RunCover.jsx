// The cover of a run in Tiles and Rows: a small version of the image that stands for it (cover.js), made by the image
// server. Pages have hundreds of runs: a run's files are listed once it's on the screen, for a moment (people scroll past
// the others).
import { useEffect, useEffectEvent, useMemo, useState } from "react";
import { useInView } from "react-intersection-observer";
import { useQuery } from "@tanstack/react-query";

import { manifestQuery } from "../api/queries";
import { useSiteConfig } from "../hooks/server";
import { is_same_data } from "../utils/sameData";
import { cover_sources, covers_of, file_in, rank_covers } from "./cover";
import { fit_of } from "./fit";
import { VideoFrame } from "./VideoFrame";
import styles from "./layouts.module.css";

const settle_ms = 100;
const nothing = {};
// how many of its images we try, when some can't be shown
const max_tries = 3;
const pixels = side => side * Math.min(2, Math.ceil(window.devicePixelRatio || 1));

// Tries the URLs one after the other. onFailed: none works
export const Picture = ({ urls, ratio, onFailed, onLoaded, ...props }) => {
  const [index, setIndex] = useState(0);
  const [fit, setFit] = useState(null);
  return <img
    alt=""
    draggable={false}
    decoding="async"
    src={urls[index]}
    data-fit={fit ?? undefined}
    onLoad={event => {
      const { naturalWidth, naturalHeight } = event.currentTarget;
      setFit(fit_of(naturalWidth / naturalHeight, ratio));
      onLoaded?.();
    }}
    onError={() => index + 1 < urls.length ? setIndex(index + 1) : onFailed?.()}
    {...props}
  />;
};

// While the pointer is on the tile, a label with the reference's name: its image shows in place of the run's for as
// long as the pointer is on it, or people hold Space (peek.js)
const Reference = ({ peeked, output, output_ref, path, manifest, label, color, side, ratio, image_servers }) => {
  const [pointed, setPointed] = useState(false);
  const shown = pointed || peeked;
  const [state, setState] = useState('loading');
  const { data: files } = useQuery(manifestQuery(output_ref));
  const file = file_in(files, path, 'reference');
  const urls = useMemo(() => file ? cover_sources({ output: output_ref, path: file }, files, image_servers, side).urls : null, [output_ref, file, files, image_servers, side]);
  if (!urls || state === 'failed' || output_ref.id === output.id) return null;
  if (is_same_data(file, manifest[path], files[file])) return <span className={styles.chip}>Same image</span>;
  return <>
    <Picture key={urls[0]} urls={urls} ratio={ratio} className={styles.reference} data-shown={shown || undefined} onLoaded={() => setState('loaded')} onFailed={() => setState('failed')}/>
    {state === 'loaded' && <span
      className={styles.flip}
      style={{ '--side': color?.hex, '--side-text': color?.text }}
      data-shown={shown || undefined}
      onPointerEnter={() => setPointed(true)}
      onPointerLeave={() => setPointed(false)}
      data-testid="cover-reference"
    >{label}</span>}
  </>;
};

const LoadedCover = ({ output, output_ref, config, controls, views_order, facts, onRegisterOutputOptions, labels, side, ratio, hovered, peeked, fallback }) => {
  const { data: manifest, isError } = useQuery(manifestQuery(output));
  const image_servers = useSiteConfig()?.image_servers;
  const { covers, views, options, should_register } = useMemo(
    () => manifest ? covers_of({ output, manifest, config, controls, views_order }) : nothing,
    [output, manifest, config, controls, views_order],
  );
  // the page's View options list the visualizations and the options (frames...) of the runs it knows, like with cards
  const register = useEffectEvent(() => onRegisterOutputOptions?.(output.id, options, manifest, views.filter(view => view.automatic).map(view => view.name)));
  useEffect(() => { if (should_register) register(); }, [should_register, output.id, options, manifest]);

  // facts: null until the list knows which image it shows
  const ranked = useMemo(() => covers && facts ? rank_covers(covers, facts).slice(0, max_tries) : null, [covers, facts]);
  // formats that neither the image server nor browsers read: the next image
  const [failed, setFailed] = useState(nothing);
  const cover = ranked?.find(({ path }) => !failed[path]);
  const { path, kind } = cover ?? nothing;
  const width = pixels(side);
  const sources = useMemo(() => path ? cover_sources({ output, path, kind }, manifest, image_servers, width) : null, [output, path, kind, manifest, image_servers, width]);
  if (isError || (ranked && !cover)) return fallback;
  if (!sources) return null;
  const onFailed = () => setFailed(failed => ({ ...failed, [path]: true }));
  if (sources.video) return <VideoFrame key={sources.video} src={sources.video} {...{ side: width, ratio, onFailed }} data-testid="run-cover"/>;
  return <>
    <Picture key={sources.urls[0]} urls={sources.urls} {...{ ratio, onFailed }} data-testid="run-cover"/>
    {(hovered || peeked) && kind === 'image' && output_ref?.output_dir_url && <Reference
      {...{ peeked, output, output_ref, path, manifest, side: width, ratio, image_servers }}
      label={labels?.reference} color={labels?.colors?.reference}
    />}
  </>;
};

/**
 * side: how large the image is on the screen, in px. ratio: of its frame. hovered: offers the reference's image. peeked: shows it.
 * facts: useCoverFacts(). fallback: what shows for a run without images. The rest: the page's (config, controls, views_order,
 * onRegisterOutputOptions, labels).
 */
export const RunCover = ({ output, className, ...props }) => {
  const { ref, inView } = useInView({ rootMargin: '300px 0px', fallbackInView: true });
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (!inView || seen) return undefined;
    const timer = setTimeout(() => setSeen(true), settle_ms);
    return () => clearTimeout(timer);
  }, [inView, seen]);
  return <div ref={ref} className={className} data-run-cover>
    {!output.output_dir_url ? props.fallback : seen && <LoadedCover output={output} {...props}/>}
  </div>;
};
