// The simulation, or its images, as large as the screen. The whole page goes full screen, and they cover it (simulation.css):
// were they the element shown, menus and messages, which are elsewhere in the page, wouldn't show. An image can go full
// screen from there: leaving it comes back here.
import { useEffect, useState } from "react";

/** [what covers the screen: null, 'simulation' or 'images', show(what)] */
export const useFullScreen = () => {
  const [shown, setShown] = useState(null);
  const full = shown !== null;
  useEffect(() => {
    if (!full) return;
    const page = document.documentElement;
    // Esc, or the browser's own controls
    const onChange = () => { if (!document.fullscreenElement) setShown(null); };
    document.addEventListener('fullscreenchange', onChange);
    return () => {
      document.removeEventListener('fullscreenchange', onChange);
      // also when people leave the simulation, e.g. back to the runs
      if (document.fullscreenElement === page) document.exitFullscreen().catch(() => {});
    };
  }, [full]);
  const show = what => {
    // where browsers refuse it (e.g. in some iframes), they still take the whole window
    if (what && !full) document.documentElement.requestFullscreen?.().catch(() => {});
    setShown(what);
  };
  return [shown, show];
};
