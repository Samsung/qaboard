// The simulation as large as the screen. The whole page goes full screen, and the simulation covers it (simulation.css):
// were it the element shown, menus and messages, which are elsewhere in the page, wouldn't show. An image can go full
// screen from there: leaving it comes back here.
import { useEffect, useState } from "react";

/** [full, toggle] */
export const useFullScreen = () => {
  const [full, setFull] = useState(false);
  useEffect(() => {
    if (!full) return;
    const page = document.documentElement;
    // Esc, or the browser's own controls
    const onChange = () => { if (!document.fullscreenElement) setFull(false); };
    document.addEventListener('fullscreenchange', onChange);
    return () => {
      document.removeEventListener('fullscreenchange', onChange);
      // also when people leave the simulation, e.g. back to the runs
      if (document.fullscreenElement === page) document.exitFullscreen().catch(() => {});
    };
  }, [full]);
  const toggle = () => {
    // where browsers refuse it (e.g. in some iframes), the simulation still takes the whole window
    if (!full) document.documentElement.requestFullscreen?.().catch(() => {});
    setFull(!full);
  };
  return [full, toggle];
};
