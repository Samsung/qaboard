// A small version of the image (image.placeholder, sources.js), under OpenSeadragon's canvas until the image's own pixels
// cover it. It follows the zoom and pan, for those who don't wait.
import { useEffect, useRef, useState } from 'react';

// Before we ask for the larger version
const SLOW_MS = 400;

// image: what identifies the image (imageKey), null while the app looks for it. loaded: all the pixels in view are there
export const Placeholder = ({ controller, url, larger, image, loaded, filter }) => {
  const element = useRef(null);
  // The image that was loaded once: its pixels cover the pane from then on, also those of the previous zoom while the next
  // ones load. We're then not seen through a transparent image.
  const [covered, setCovered] = useState(null);
  if (loaded && image && covered !== image) setCovered(image);
  const [failed, setFailed] = useState(null);
  const [ready, setReady] = useState(null);
  const src = larger && ready === larger ? larger : url;
  const shown = failed !== src && !(image && covered === image);
  useEffect(() => {
    if (!shown || !larger) return undefined;
    const picture = new Image();
    const loaded = () => setReady(larger);
    picture.addEventListener('load', loaded);
    const timer = setTimeout(() => { picture.src = larger; }, SLOW_MS);
    return () => {
      clearTimeout(timer);
      picture.removeEventListener('load', loaded);
      // stops the download
      picture.src = '';
    };
  }, [shown, larger]);
  useEffect(() => shown ? controller.onDraw(() => {
    const at = controller.imageTransform('a');
    const width = controller.images.a?.width;
    const pane = element.current?.parentElement?.clientWidth;
    if (!at || !width || !pane) return;
    element.current.style.transform = `translate(${at.origin.x}px, ${at.origin.y}px) scale(${at.scale * width / pane})`;
  }) : undefined, [controller, shown]);
  return shown ? <img ref={element} className="qiv-placeholder" src={src} alt="" draggable={false} style={{ filter }} onError={() => setFailed(src)} /> : null;
};
