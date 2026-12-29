// The statistics of the region on screen, computed once it stops moving
import { useEffect, useEffectEvent, useState } from 'react';

import { analyzeImage, forgetGuess } from './imageAnalysis';
import { imageKey } from './sources';

const roundRegion = region => region && {
  x: Math.max(0, Math.floor(region.x)),
  y: Math.max(0, Math.floor(region.y)),
  w: Math.max(1, Math.round(region.w)),
  h: Math.max(1, Math.round(region.h)),
};
const sameRegion = (a, b) => !!a && !!b && a.x === b.x && a.y === b.y && a.w === b.w && a.h === b.h;

// The region in view, once it stopped moving for `still` ms. The viewers can draw on every frame without moving, e.g.
// while tiles load or fail: waiting for the draws to stop could wait forever.
export const watchStillRegion = (controller, onRegion, { still = 400, every = 100 } = {}) => {
  let seen;
  let check = null;
  let timer = null;
  const update = () => {
    if (check !== null) return;
    check = setTimeout(() => {
      check = null;
      const next = roundRegion(controller.visibleRegion());
      if (seen !== undefined && (seen === next || sameRegion(seen, next))) return;
      seen = next;
      clearTimeout(timer);
      timer = setTimeout(() => onRegion(next), still);
    }, every);
  };
  update();
  const stop = controller.onDraw(update);
  return () => {
    stop();
    clearTimeout(check);
    clearTimeout(timer);
  };
};

// The analysis of the images' values over the view, once it stops moving: { status, progress, results: { a, b }, error }
export const useImageAnalysis = ({ controller, images, comparing, sizes, getPixels, getImageAnalysis, setting, active }) => {
  const [region, setRegion] = useState(null);
  useEffect(() => {
    if (!active) return;
    return watchStillRegion(controller, next => setRegion(previous => sameRegion(previous, next) ? previous : next));
  }, [controller, active]);

  const [state, setState] = useState({ status: 'idle' });
  const [version, setVersion] = useState(0);
  const key_a = images.a ? imageKey(images.a) : '';
  const key_b = comparing && images.b ? imageKey(images.b) : '';
  const key = JSON.stringify([region, setting, key_a, key_b, version]);
  const run = useEffectEvent(signal => {
    const names = comparing && images.b ? ['a', 'b'] : ['a'];
    const progress = Object.fromEntries(names.map(name => [name, [0, 1]]));
    setState(previous => ({ ...previous, status: 'loading', progress: 0 }));
    // the other image's region: the same place, in its own pixels
    const regionOf = name => {
      if (name === 'a' || !sizes.a?.width || !sizes[name]?.width) return region;
      const sx = sizes[name].width / sizes.a.width;
      const sy = sizes[name].height / sizes.a.height;
      return roundRegion({ x: region.x * sx, y: region.y * sy, w: region.w * sx, h: region.h * sy });
    };
    Promise.all(names.map(name => analyzeImage(getPixels, images[name], regionOf(name), sizes[name], setting, {
      signal,
      getImageAnalysis,
      onProgress: (done, total) => {
        progress[name] = [done, total];
        const [d, t] = Object.values(progress).reduce(([d, t], [a, b]) => [d + a, t + b], [0, 0]);
        setState(previous => ({ ...previous, progress: d / t }));
      },
    }))).then(results => {
      if (signal.aborted) return;
      setState({ status: 'ready', results: { a: results[0], b: results[1] ?? null } });
    }, error => {
      if (signal.aborted || error?.name === 'AbortError') return;
      setState({ status: 'error', error: error?.message ?? String(error) });
    });
  });
  // `key` says what to analyze
  const ready = active && !!region && !!getPixels && !!images.a;
  useEffect(() => {
    if (!ready) return;
    const abort = new AbortController();
    // oxlint-disable-next-line react/set-state-in-effect -- it starts the analysis, which says how it goes
    run(abort.signal);
    return () => abort.abort();
  }, [ready, key]);
  const guessAgain = () => {
    forgetGuess(images.a);
    if (images.b) forgetGuess(images.b);
    setVersion(v => v + 1);
  };
  return { ...state, guessAgain, region };
};
