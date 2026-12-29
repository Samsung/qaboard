import { useSyncExternalStore } from "react";

const onResize = callback => {
  window.addEventListener('resize', callback);
  return () => window.removeEventListener('resize', callback);
};
export const useWindowSize = () => ({
  width: useSyncExternalStore(onResize, () => window.innerWidth),
  height: useSyncExternalStore(onResize, () => window.innerHeight),
});
