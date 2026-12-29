// A video that isn't a run's, by its URL: an input (src/inputs/InputPicture.jsx). The other props are VideoCompare's, e.g. its annotations
import { VideoCompare } from './VideoCompare';
import '../images/image-viewer-theme.css';

export const VideoUrlViewer = ({ src, ...props }) => <VideoCompare className="qaboard-image-viewer qaboard-video-viewer" style={{ width: '100%', maxWidth: '100%' }} video={{ url: src }} {...props}/>;

export default VideoUrlViewer;
