// A run's image next to the reference's, in the web app's image viewer (src/image-viewer/): side by side, wipe, one
// at a time, their difference, synced zoom, the values under the pointer.
// Where the pixels come from:
// - the images `look_at_output` sent with its answer (PNG, at most its `max_size`): always there, what the model saw;
// - the image server of QA-Board, tile by tile, like in the web app, when the app can reach it: the server gives a
//   token that reads these two images and nothing else (the tool `image_access`), and the host must let the frame
//   reach QA-Board (the app declares it; hosts under HTTPS refuse a QA-Board served over HTTP). We try once, and
//   keep the images that were sent when it fails;
// - for the images of `compare_files`, the tool `read_files` answers like `image_access` when QA-Board has them, else
//   it sends the files themselves, when browsers show them.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { ImageViewer } from "../image-viewer";

import { callTool, isDark, useHost, useLooking } from "./host";
import { isRunId, quoted, shortNames, text } from "./format";

// new, reference, new, reference...: pairs, the whole image first, then where they differ
export function pairs(images) {
  const found = [];
  for (let i = 0; i < images.length; i++) {
    const a = images[i], b = images[i + 1];
    const pair = b && a.caption.startsWith("new") && b.caption.startsWith("reference");
    found.push({ new: a, reference: pair ? b : null, what: a.caption.replace(/^(new|reference)\s*—\s*/, "") });
    if (pair) i++;
  }
  return found;
}

const NO_REGIONS = [];
// The token expires: asked again a little before
const RENEW_BEFORE = 2 * 60 * 1000;

// An image file as a data: URL, null for anything else
const as_url = file => /^image\/(png|jpeg|webp|gif|bmp|avif)$/.test(file?.mime) && typeof file.data === "string" && /^[A-Za-z0-9+/]+=*$/.test(file.data)
  ? `data:${file.mime};base64,${file.data}` : null;

// [stream, trying]: { new, reference, headers } once the image server answers the app, or { files: { new, reference } },
// the files' URLs; null when we have neither. `trying` until we know
function useStream(data, wanted) {
  const [state, setState] = useState({ stream: null, trying: wanted });
  const token = useRef(null);
  // a string: effects compare what they depend on
  const request = JSON.stringify(data.compared ? ["read_files", data.compared]
    : ["image_access", { run_id: data.run_id, path: data.path, ...(data.reference_run_id ? { reference_run_id: data.reference_run_id } : {}) }]);
  useEffect(() => {
    if (!wanted) return undefined;
    let current = true;
    let timer = null;
    const [tool, args] = JSON.parse(request);
    const ask = async first => {
      let stream = null;
      try {
        const access = (await callTool(tool, args, { fresh: !first })).structuredContent || {};
        const files = access.view === "image_files" && { new: as_url(access.new), reference: as_url(access.reference) };
        if (current && files && files.new && files.reference) return void (stream = { files });
        if (!current || typeof access.token !== "string" || typeof access.new !== "string") return;
        token.current = access.token;
        // the same request the viewer makes: through the host's policy, to the server, with the token
        if (first && (await fetch(`${access.new}/info.json`, { headers: { Authorization: `Bearer ${access.token}` } })).ok)
          stream = { new: access.new, reference: typeof access.reference === "string" ? access.reference : null };
        const left = Date.parse(access.expires_at) - Date.now();
        // (timers overflow past 24 days, and fire at once)
        if (Number.isFinite(left) && (stream || !first)) timer = setTimeout(() => ask(false), Math.min(Math.max(30_000, left - RENEW_BEFORE), 6 * 3600 * 1000));
      } catch {
        // an older server, a host without tool calls or that doesn't let the frame reach QA-Board: the images sent
      } finally {
        if (current && first) setState({ stream, trying: false });
      }
    };
    ask(true);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [wanted, request]);
  // the viewer asks for each request: the token of the moment
  const headers = useCallback(() => ({ Authorization: `Bearer ${token.current}` }), []);
  return [state.stream && { ...state.stream, headers }, state.trying];
}

export function Images({ images, data }) {
  const { context, capabilities } = useHost();
  const fullscreen = context.displayMode === "fullscreen";
  const all = useMemo(() => pairs(images), [images]);
  const [shown, setShown] = useState(0);
  const [mode, setMode] = useState("side-by-side");
  const [view, setView] = useState(null);
  const pair = all[Math.min(shown, all.length - 1)];
  // the whole image streams; a region the tool was asked for, or a file the image server can't read, doesn't
  const whole = all[0]?.what === "whole image";
  const [stream, trying] = useStream(data, whole && !!capabilities.serverTools && (!!data.compared || isRunId(data.run_id)) && typeof data.path === "string");
  const full = !!stream && shown === 0;  // the image's own pixels, not a preview
  const streamed = full && !stream.files;

  // Where they differ, outlined on the whole image: the regions are in the image's own pixels
  const [image_width, image_height] = Array.isArray(data.size) && data.size.every(Number.isFinite) ? data.size : [];
  const region_sets = useMemo(() => {
    const regions = (Array.isArray(data.regions) ? data.regions : [])
      .filter(r => r && [r.x, r.y, r.w, r.h].every(Number.isFinite))
      .map((r, i) => ({ x: r.x, y: r.y, w: r.w, h: r.h, label: `#${i + 1}`, imageWidth: image_width, imageHeight: image_height }));
    // without the image's size, only on the image itself: the one that streams
    return regions.length && (image_width || full) ? [{ id: "differences", label: "Where they differ", overview: true, announce: true, noun: "differences", regions }] : NO_REGIONS;
  }, [data.regions, image_width, image_height, full]);

  const names = data.names && shortNames(data.names);
  const side = (image, which, run) => image && {
    ...(streamed && stream[which] ? { iiif: stream[which], headers: stream.headers } : {}), url: full && stream.files ? stream.files[which] : image.src,
    label: names ? `${which} · ${names[which]}` : run ? `${which} · run ${text(run)}` : which,
  };
  const image = side(pair?.new, "new", data.run_id);
  const reference = side(pair?.reference, "reference", data.reference_run_id);

  const onViewChange = useCallback(next => setView(next), []);
  const zoomed = full && view && (view.w < view.width * 0.98 || view.h < view.height * 0.98);
  useLooking(3, [
    reference ? `the images ${{ "side-by-side": "side by side", wipe: "with a wipe", single: "one at a time", difference: "and their difference" }[mode] ?? ""}` : "",
    !full && shown > 0 ? quoted(pair.what) : "",
    zoomed ? `zoomed on the region x=${view.x} y=${view.y} ${view.w}x${view.h} of the ${view.width}x${view.height} image (${names ? "compare_files" : "look_at_output"}'s region=[${view.x}, ${view.y}, ${view.w}, ${view.h}] shows it)` : "",
  ].filter(Boolean).join(", "));

  if (!pair) return null;
  return <div className="qa-images">
    {/* the crops the server made where the images differ: the sharpest we have of these places, until the image streams */}
    {all.length > 1 && !stream && !trying && <div className="qa-row qa-images-bar">
      <span className="qa-row qa-group" role="group" aria-label="What is shown">
        {all.map((p, i) => <button type="button" className="qa-button" key={i} aria-pressed={i === shown} onClick={() => setShown(i)}>
          {p.what === "whole image" ? "Whole image" : p.what.replace(/^difference (#\d+).*$/, "Difference $1")}
        </button>)}
      </span>
    </div>}
    <ImageViewer
      key={shown}
      image={image} reference={reference}
      mode={mode} onModeChange={setMode}
      regionSets={shown === 0 ? region_sets : NO_REGIONS}
      defaultRegionSet={shown === 0 && region_sets.length ? "differences" : undefined}
      defaultPixelValues="display"
      theme={isDark(context) ? "dark" : "light"}
      maxHeight={fullscreen ? height => height - 220 : 520}
      onViewChange={onViewChange}
    />
    <div className="qa-muted qa-small qa-images-note">{trying ? "\u00a0" : streamed
      ? "The full image, streamed from QA-Board: zoom in to its pixels. Values are the display's, 8-bit."
      : full ? "The files themselves: zoom in to their pixels. Values are the display's, 8-bit."
        : `A preview, as it was sent to the chat (scaled down, 8-bit).${names ? "" : " For the image's pixels and its own values, open it in QA-Board's image viewer."}`}</div>
  </div>;
}

export default Images;
