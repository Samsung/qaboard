// What the viewer of inputs (InputViewer.jsx) will need, loaded before people ask for it, and only what's cheap:
// - its code, once the page with the grid has nothing else to do, or when the pointer is on a tile
// - what the server says of the input under the pointer
// - in the viewer, the next and previous inputs: what the server says of them, and a picture. It's the file when it's small, else
//   the server's preview (~100 KB), which shows until the image's own pixels are there
// Nothing on slow connections, nor when people ask browsers to save data.
import { useEffect } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { file_kind, inputQuery, is_browser_image, thumbnail_url } from "./api";
import { input_pictures } from "./pictures";
import { useSiteConfig } from "../hooks/server";
import { ref } from "../publicIds";

export const loadInputImage = () => import("./InputImage");

// it's only sooner: opening an input tries again, and says when it fails
const load = () => { loadInputImage().catch(() => {}); };

export const can_preload = (connection = navigator.connection) => !connection?.saveData && !/(^|-)[23]g$/.test(connection?.effectiveType ?? '');

// The pointer stays that long on a tile before we ask about its input: not for all those it crosses
const hover_ms = 100;

// For the pages with a grid: loads the viewer's code when the browser is idle, once there are inputs (`enabled`)
// => what to call with an input when the pointer comes on its tile. It returns what to call when it leaves
export const usePreloadedViewer = (project, enabled) => {
  const queryClient = useQueryClient();
  useEffect(() => {
    if (!enabled || !can_preload()) return undefined;
    // Safari has no requestIdleCallback
    if (typeof requestIdleCallback === 'undefined') {
      const timer = setTimeout(load, 2000);
      return () => clearTimeout(timer);
    }
    const idle = requestIdleCallback(load, { timeout: 5000 });
    return () => cancelIdleCallback(idle);
  }, [enabled]);
  return input => {
    if (!can_preload()) return undefined;
    const timer = setTimeout(() => {
      load();
      queryClient.prefetchQuery(inputQuery(project, ref(input)));
    }, hover_ms);
    return () => clearTimeout(timer);
  };
};

// The images the browser has
const preloaded = new Set();
export const is_preloaded = url => preloaded.has(url);

// Resolves once the browser has the image: failures don't matter here
const preload_image = (url, signal) => new Promise(resolve => {
  if (signal.aborted || is_preloaded(url)) return resolve();
  const image = new Image();
  // like the image viewer asks for it: browsers ask the server or their disk again for the other mode
  image.crossOrigin = 'anonymous';
  image.fetchPriority = 'low';
  image.addEventListener('load', () => { preloaded.add(url); resolve(); });
  image.addEventListener('error', resolve);
  // stops the download
  signal.addEventListener('abort', () => { image.src = ''; resolve(); }, { once: true });
  image.src = url;
});

// The files preloaded whole: the viewer shows them as they are
const max_file_bytes = 2 * 1024 ** 2;

export const preloadInput = async ({ queryClient, project, input, image_servers, signal }) => {
  const data = await queryClient.fetchQuery(inputQuery(project, ref(input))).catch(() => undefined);
  if (signal.aborted || !data || data.is_folder || (file_kind(input.path) ?? 'image') !== 'image') return;
  const [{ image, preview }] = input_pictures({ project, input, data, image_servers });
  if (!preview && !image.iiif && is_browser_image(input.path) && data.size <= max_file_bytes) return preload_image(image.url, signal);
  await preload_image(thumbnail_url(project, input, 1024), signal);
};

// How long people stay on an input before we load those around it: not while they go through many
const settled_ms = 300;

// `around`: the inputs next to the one shown, the likeliest next first
export const usePreloadedInputs = ({ project, around }) => {
  const queryClient = useQueryClient();
  const { image_servers } = useSiteConfig();
  const ids = around.filter(Boolean).map(input => input.id).join(' ');
  useEffect(() => {
    if (!ids || !can_preload()) return undefined;
    const abort = new AbortController();
    const timer = setTimeout(async () => {
      // one at a time: making a preview takes the server's CPU
      for (const input of around.filter(Boolean)) {
        if (abort.signal.aborted) return;
        await preloadInput({ queryClient, project, input, image_servers, signal: abort.signal });
      }
    }, settled_ms);
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
    // oxlint-disable-next-line react/exhaustive-deps -- when the inputs change, not their objects
  }, [queryClient, project, ids]);
};
