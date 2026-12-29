// A video that isn't a run's, by its URL: an input (src/inputs/InputPicture.jsx). The other props are VideoCompare's, e.g. its annotations
import { useQuery } from '@tanstack/react-query';

import { useUser } from '../../hooks/server';
import { infoQuery } from './infoQuery';
import { VideoCompare } from './VideoCompare';
import '../images/image-viewer-theme.css';

// With the file's own frame times, when the server can read them: the frames of a variable rate can't be guessed. Without, or for visitors,
// the viewer estimates their rate
export const VideoUrlViewer = ({ src, ...props }) => {
  const signed_in = !!useUser()?.is_logged;
  const { data: info, isLoading } = useQuery({ ...infoQuery(src), enabled: signed_in && !!src?.startsWith('/s/') });
  return <VideoCompare
    className="qaboard-image-viewer qaboard-video-viewer" style={{ width: '100%', maxWidth: '100%' }}
    video={{ url: src, info }} infoLoading={isLoading} {...props}
  />;
};

export default VideoUrlViewer;
