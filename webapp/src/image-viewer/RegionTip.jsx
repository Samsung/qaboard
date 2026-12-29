import { useLayoutEffect, useRef, useState } from 'react';
import { tipPlace } from './regionLayout';

// Whose region it is and what's said of it, at the pointer's region
export const RegionTip = ({ region, box, labels, className = '' }) => {
  const tip = useRef(null);
  const [sizes, setSizes] = useState(null);
  // before it's painted: what it says changes with the region
  useLayoutEffect(() => {
    const { offsetWidth: width, offsetHeight: height, parentElement: { clientWidth, clientHeight } } = tip.current;
    if (![width, height, clientWidth, clientHeight].every((value, i) => value === sizes?.[i])) setSizes([width, height, clientWidth, clientHeight]);
  }, [region, sizes, className]);
  const [width, height, pane_width, pane_height] = sizes ?? [0, 0, 0, 0];
  return <div ref={tip} className={`qiv-outline-tip ${className}`} style={tipPlace(region, box, { width, height }, { width: pane_width, height: pane_height }, labels)}>
    {region.layer && <div className="qiv-muted">{region.layer.label}{region.layer.owner && ` · ${region.layer.owner}`}</div>}
    {region.description && <div className="qiv-outline-description">{region.description}</div>}
  </div>;
};
