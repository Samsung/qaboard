import { useCallback, useSyncExternalStore } from 'react';

const media = query => typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(query) : null;
export const matches_media = query => !!media(query)?.matches;
// Calls `callback` when the window starts or stops matching. Returns how to stop
export const subscribe_media = (query, callback) => {
  const list = media(query);
  list?.addEventListener?.('change', callback);
  return () => list?.removeEventListener?.('change', callback);
};
// Whether the window matches a media query, now: "(max-width: 760px)"
export const useMediaQuery = query => useSyncExternalStore(useCallback(callback => subscribe_media(query, callback), [query]), () => matches_media(query), () => false);
