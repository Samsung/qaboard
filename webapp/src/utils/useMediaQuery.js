// @ts-check
import { useCallback, useSyncExternalStore } from 'react';

/** @type {(query: string) => MediaQueryList | null} */
const media = query => typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(query) : null;
/** @type {(query: string) => boolean} */
export const matches_media = query => !!media(query)?.matches;
// Calls `callback` when the window starts or stops matching. Returns how to stop
/** @type {(query: string, callback: () => void) => () => void} */
export const subscribe_media = (query, callback) => {
  const list = media(query);
  list?.addEventListener?.('change', callback);
  return () => list?.removeEventListener?.('change', callback);
};
// Whether the window matches a media query, now: "(max-width: 760px)"
/** @type {(query: string) => boolean} */
export const useMediaQuery = query => useSyncExternalStore(useCallback(callback => subscribe_media(query, callback), [query]), () => matches_media(query), () => false);
