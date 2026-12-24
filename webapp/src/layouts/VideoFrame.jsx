// A frame from the middle of a video, as a cover: videos start with black, titles... Browsers read the part of the file
// they need. The video is let go once drawn: they only play so many at a time, and pages have hundreds of runs.
import { useRef, useState } from "react";

import { fit_of } from "./fit";

export const VideoFrame = ({ src, side, ratio, onFailed, ...props }) => {
  const canvas = useRef(null);
  const [fit, setFit] = useState(null);
  const draw = ({ currentTarget: video }) => {
    const { videoWidth: width, videoHeight: height } = video;
    const scale = Math.min(1, side / Math.max(width, height));
    if (!(scale > 0)) return onFailed?.();
    canvas.current.width = Math.round(width * scale);
    canvas.current.height = Math.round(height * scale);
    canvas.current.getContext('2d')?.drawImage(video, 0, 0, canvas.current.width, canvas.current.height);
    setFit(fit_of(width / height, ratio));
    // without it, it goes on loading
    video.removeAttribute('src');
    video.load();
    return undefined;
  };
  return <>
    <canvas ref={canvas} data-fit={fit ?? undefined} aria-hidden {...props}/>
    {fit === null && <video
      src={src}
      muted
      playsInline
      preload="metadata"
      hidden
      // a live or broken file has no duration: its beginning
      onLoadedMetadata={({ currentTarget: video }) => { video.currentTime = Number.isFinite(video.duration) ? video.duration / 2 : 0.01; }}
      onSeeked={draw}
      onError={() => onFailed?.()}
    />}
  </>;
};
