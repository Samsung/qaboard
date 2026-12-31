// Binary files next to the reference's: what they may be, what changed, as an image, numbers, records, bytes...
// Docs: /docs/viewers#binary-files. The viewer itself is standalone (binary/BinaryReport.jsx); here, it reads runs' files, by ranges
// (binaryFile.js), and what people choose goes in the page's link.
//
// In qaboard.yaml: type: binary, and optionally layout: uint16 640x480, struct: "float x, y; uint32_t id;", lens: numbers...
import { useEffect, useMemo, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, ProgressBar } from "@blueprintjs/core";

import { useLabels } from "../comparison/useComparison";
import { is_running } from "../runs/runStatus";
import { is_same_data } from "../utils/sameData";
import { loadable } from "../utils/loadable";
import { run_file_url } from "../utils/paths";
import { ViewerError, ViewerLoading } from "./ViewerStates";
import { BinaryReport } from "./binary/BinaryReport";
import { short_size } from "./binary/explain";
import { binaryQuery } from "./binaryFile";
import "./images/image-viewer-theme.css";

const TextViewer = loadable(() => import('./textViewer'), { fallback: () => <ViewerLoading/> });

const OPTIONS = ['layout', 'struct', 'skip', 'lens', 'colormap', 'frame', 'at'];
const picked = object => Object.fromEntries(OPTIONS.filter(key => object?.[key] !== undefined && object[key] !== null).map(key => [key, object[key]]));

// The control `binary` in the page's link: { path, ...what people chose }. It's the same for all the runs: a layout is the file's, not the run's.
const LINK_AFTER = 500;
const useLinked = (control, path, onControlsChange) => {
  const linked = control !== null && typeof control === 'object' && control.path === path ? control : null;
  const latest = useRef({ timer: null, chosen: {} });
  useEffect(() => {
    const { current } = latest;
    return () => clearTimeout(current.timer);
  }, []);
  if (!onControlsChange) return {};
  return {
    view: linked ? picked(linked) : undefined,
    // moving through bytes with the arrow keys isn't a change of address per byte
    onView: patch => {
      const { current } = latest;
      current.chosen = { ...picked(linked), ...current.chosen, ...patch };
      clearTimeout(current.timer);
      current.timer = setTimeout(() => {
        onControlsChange({ binary: { path, ...picked(current.chosen) } });
        current.chosen = {};
      }, LINK_AFTER);
    },
  };
};

// The server only sends the file whole: we ask first
const AskWhole = ({ files, onReady }) => {
  const [progress, setProgress] = useState(null);
  const [error, setError] = useState(null);
  const total = files.reduce((sum, { size }) => sum + (size ?? 0), 0);
  const download = async () => {
    setProgress(0);
    setError(null);
    const done = files.map(() => 0);
    try {
      onReady(await Promise.all(files.map((file, i) => (file.whole_only ? file.download(bytes => { done[i] = bytes; if (total) setProgress(done.reduce((a, b) => a + b, 0) / total); }) : file))));
    } catch (failure) {
      setError(failure);
      setProgress(null);
    }
  };
  return <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center', padding: '8px 0' }}>
    <span>The server can only send this file whole{total ? `: ${short_size(total)}` : ''}.</span>
    {progress === null ? <Button size="small" icon="download" text="Download and show it" onClick={download}/> : <span style={{ width: 160 }}><ProgressBar value={progress}/></span>}
    {error && <span role="alert">It failed: {error.message}</span>}
  </div>;
};

// - fallback_to_text: nobody said the file is binary: if it's text, it's shown as text
const BinaryViewer = ({
  output_new, output_ref, path, path_ref = path, manifests, labels: labels_, height, style, fullscreen, onControlsChange, binary, fallback_to_text,
  layout, struct, skip, lens, colormap, frame, ...props
}) => {
  const labels = useLabels(labels_);
  const [whole, setWhole] = useState(null);
  const linked = useLinked(binary, path, onControlsChange);
  const listed = manifests?.reference;
  const identical = is_same_data(path, manifests?.new?.[path], listed?.[path_ref]);
  const has_reference = !!output_ref?.output_dir_url && output_ref.id !== output_new?.id && !identical && (!listed || !!listed[path_ref]);
  const url_new = run_file_url(output_new, path), url_ref = has_reference ? run_file_url(output_ref, path_ref) : undefined;
  const file_new = useQuery(binaryQuery(url_new, { is_running: is_running(output_new), size: manifests?.new?.[path]?.st_size }));
  const file_ref = useQuery(binaryQuery(url_ref, { is_running: is_running(output_ref), size: listed?.[path_ref]?.st_size }));
  const names = useMemo(() => ({
    first: labels?.new ?? 'new', second: labels?.reference ?? 'reference',
    ...(labels?.colors ? { colors: { first: labels.colors.new, second: labels.colors.reference } } : {}),
  }), [labels]);
  if (file_new.isError) return <ViewerError path={path} error={file_new.error}/>;
  if (!file_new.data || (url_ref && file_ref.isPending)) return <ViewerLoading height={style?.height ?? height}/>;
  const files = [file_new.data, ...(url_ref && file_ref.data ? [file_ref.data] : [])];
  const text = <TextViewer {...props} output_new={output_new} output_ref={output_ref} path={path} path_ref={path_ref} manifests={manifests} labels={labels_} style={style}/>;
  const read = files.some(file => file.whole_only) ? (whole?.of === file_new.data ? whole.sources : null) : files;
  if (!read) return <AskWhole files={files} onReady={sources => setWhole({ of: file_new.data, sources })}/>;
  const pixels = parseInt(height ?? style?.height, 10);
  return <>
    {url_ref && file_ref.isError && <ViewerError path={path_ref} error={file_ref.error}/>}
    <BinaryReport
      key={`${url_new} ${url_ref}`}
      first={read[0]} second={read[1] ?? null} path={path} path_ref={path_ref} labels={names}
      initial={picked({ layout, struct, skip, lens, colormap, frame })}
      {...linked}
      identical={identical && !!output_ref}
      height={fullscreen ? window.innerHeight - 80 : pixels || undefined}
      fallback={fallback_to_text ? text : undefined}
      sync_key={output_new?.test_input_path}
    />
  </>;
};

export default BinaryViewer;
