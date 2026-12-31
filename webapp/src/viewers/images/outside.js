// Where the image viewers under it show their tools, values and analysis, when it isn't around their images: { tools, values,
// analysis, icons, gap, evenly, onStageSize, sensor, showAnalysis, onShowAnalysisChange, showRegions, onShowRegionsChange, withoutReference, onWithoutReferenceChange, fullScreen }, see `outside` in the viewer's README.md. Apart from the viewer, that loads later.
import { createContext } from 'react';

export const ImageViewerOutside = createContext(null);
