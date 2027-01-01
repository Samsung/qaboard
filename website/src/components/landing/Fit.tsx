// A shot or a clip as large as its box allows, whatever its shape: the box doesn't grow with a tall one, so that picking
// another picture doesn't move the page. Its child is a <Shot> or a <Clip> with a literal id (the build checks them).
import React, {type CSSProperties, type ReactElement} from 'react';
import {useShot} from '@site/src/components/media';
import styles from './Fit.module.css';

const BOX = 16 / 10;   // Fit.module.css's aspect-ratio

export default function Fit({children}: {children: ReactElement<{id: string}>}) {
  const shot = useShot(children.props.id);
  const size = shot.status === 'published' ? shot.entry : shot.status === 'planned' ? shot.planned : null;
  const ratio = size?.width && size?.height ? size.width / size.height : BOX;
  return (
    <div className={styles.box}>
      <div className={styles.media} style={{'--qb-fit': `${Math.min(100, (ratio / BOX) * 100)}%`} as CSSProperties}>
        {children}
      </div>
    </div>
  );
}
