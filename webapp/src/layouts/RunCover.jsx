// The cover of a run in Tiles and Rows: a small version of its first image, made by the image server. Pages have
// hundreds of runs: a run's files are listed once it's on the screen, for a moment (people scroll past the others).
import { useEffect, useEffectEvent, useMemo, useState } from "react";
import { useInView } from "react-intersection-observer";
import { useQuery } from "@tanstack/react-query";

import { manifestQuery } from "../api/queries";
import { useSiteConfig } from "../hooks";
import { is_same_data } from "../utils";
import { cover_of, cover_urls, file_in } from "./cover";
import styles from "./layouts.module.css";

const settle_ms = 100;
// at most this much of an image is cut to fill its frame: photos are 3:2, 4:3, 16:9... others show whole
const max_cut = 0.16;
const nothing = {};
const pixels = side => side * Math.min(2, Math.ceil(window.devicePixelRatio || 1));

// Tries the URLs one after the other. onFailed: none works
const Picture = ({ urls, ratio, onFailed, onLoaded, ...props }) => {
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
      const own = naturalWidth / naturalHeight || ratio;
      setFit(1 - Math.min(own / ratio, ratio / own) <= max_cut ? 'cover' : 'contain');
      onLoaded?.();
    }}
    onError={() => index + 1 < urls.length ? setIndex(index + 1) : onFailed?.()}
    {...props}
  />;
};

// While the pointer is on the tile, a label with the reference's name: its image shows in place of the run's for as
// long as the pointer is on it
const Reference = ({ output, output_ref, path, manifest, label, color, side, ratio, image_servers }) => {
  const [shown, setShown] = useState(false);
  const [state, setState] = useState('loading');
  const { data: files } = useQuery(manifestQuery(output_ref));
  const file = file_in(files, path, 'reference');
  const urls = useMemo(() => file ? cover_urls(output_ref, file, files, image_servers, side) : null, [output_ref, file, files, image_servers, side]);
  if (!urls || state === 'failed' || output_ref.id === output.id) return null;
  if (is_same_data(file, manifest[path], files[file])) return <span className={styles.same}>Same image</span>;
  return <>
    <Picture key={urls[0]} urls={urls} ratio={ratio} className={styles.reference} data-shown={shown || undefined} onLoaded={() => setState('loaded')} onFailed={() => setState('failed')}/>
    {state === 'loaded' && <span
      className={styles.flip}
      style={{ '--side': color?.hex, '--side-text': color?.text }}
      data-shown={shown || undefined}
      onPointerEnter={() => setShown(true)}
      onPointerLeave={() => setShown(false)}
      data-testid="cover-reference"
    >{label}</span>}
  </>;
};

const LoadedCover = ({ output, output_ref, config, controls, onRegisterOutputOptions, labels, side, ratio, hovered, fallback }) => {
  const { data: manifest, isError } = useQuery(manifestQuery(output));
  const image_servers = useSiteConfig()?.image_servers;
  const { path, views, options, should_register } = useMemo(
    () => manifest ? cover_of({ output, manifest, config, controls }) : nothing,
    [output, manifest, config, controls],
  );
  // the page's View options list the visualizations and the options (frames...) of the runs it knows, like with cards
  const register = useEffectEvent(() => onRegisterOutputOptions?.(output.id, options, manifest, views.filter(view => view.automatic).map(view => view.name)));
  useEffect(() => { if (should_register) register(); }, [should_register, output.id, options, manifest]);

  const width = pixels(side);
  const urls = useMemo(() => path ? cover_urls(output, path, manifest, image_servers, width) : null, [output, path, manifest, image_servers, width]);
  const [failed, setFailed] = useState(null);
  if (isError || (manifest && (!urls || failed === urls[0]))) return fallback;
  if (!urls) return null;
  return <>
    <Picture key={urls[0]} urls={urls} ratio={ratio} onFailed={() => setFailed(urls[0])} data-testid="run-cover"/>
    {hovered && output_ref?.output_dir_url && <Reference
      {...{ output, output_ref, path, manifest, side: width, ratio, image_servers }}
      label={labels?.reference} color={labels?.colors?.reference}
    />}
  </>;
};

/**
 * side: how large the image is on the screen, in px. ratio: of its frame. hovered: offers the reference's image.
 * fallback: what shows for a run without images. The rest: the page's (config, controls, onRegisterOutputOptions, labels).
 */
export const RunCover = ({ output, className, ...props }) => {
  const { ref, inView } = useInView({ rootMargin: '300px 0px', fallbackInView: true });
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (!inView || seen) return undefined;
    const timer = setTimeout(() => setSeen(true), settle_ms);
    return () => clearTimeout(timer);
  }, [inView, seen]);
  return <div ref={ref} className={className}>
    {!output.output_dir_url ? props.fallback : seen && <LoadedCover output={output} {...props}/>}
  </div>;
};
