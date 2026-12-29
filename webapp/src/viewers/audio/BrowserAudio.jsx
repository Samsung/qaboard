// The browser's own player, for sounds we can't decode. paused: like the viewer's
import { useEffect, useRef } from 'react';

export const BrowserAudio = ({ paused = false, ...props }) => {
  const audio = useRef(null);
  useEffect(() => { if (paused) audio.current.pause(); }, [paused]);
  // oxlint-disable-next-line jsx-a11y/media-has-caption -- files that runs wrote have no captions
  return <audio controls ref={audio} {...props}/>;
};
