// The image viewer's Layers menu, out of a viewer: on a card
import { LayersMenu } from '../../image-viewer/panels';
import '../../image-viewer/image-viewer.css';
import './image-viewer-theme.css';

const LayersPopover = props => <div className="qiv qaboard-image-viewer" style={{ width: 'min(330px, 90vw)', padding: 4 }}><LayersMenu {...props}/></div>;

export default LayersPopover;
