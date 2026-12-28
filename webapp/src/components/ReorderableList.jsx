// A list people put in the order they want: they drag the rows, or press ↑ ↓ on a row's handle.
import { useState } from "react";
import { Button } from "@blueprintjs/core";

import styles from "./ReorderableList.module.css";

const nothing = { key: null, over: null };

/**
 * items: [{ key, label, content }], in the order shown. label: names the handle.
 * onMove(key, target): the row takes the place of the target's, before it when it moves up, after it when it moves down.
 */
export const ReorderableList = ({ items, onMove, ...props }) => {
  // the key of the row dragged, and of the one it's over
  const [drag, setDrag] = useState(nothing);
  const from = items.findIndex(({ key }) => key === drag.key);
  const can_move = items.length > 1;

  const onKeyDown = index => event => {
    if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
    event.preventDefault();
    const target = items[index + (event.key === 'ArrowUp' ? -1 : 1)];
    if (target) onMove(items[index].key, target.key);
  };
  const row_props = (key, index) => can_move ? {
    draggable: true,
    onDragStart: event => {
      event.dataTransfer?.setData?.('text/plain', key);
      setDrag({ key, over: null });
    },
    onDragOver: event => {
      if (from < 0) return;
      event.preventDefault();
      if (drag.over !== key) setDrag({ ...drag, over: key });
    },
    onDrop: event => {
      if (from < 0) return;
      event.preventDefault();
      if (index !== from) onMove(drag.key, key);
      setDrag(nothing);
    },
    onDragEnd: () => setDrag(nothing),
  } : {};
  const class_of = (key, index) => [
    styles.row,
    from >= 0 && index === from && styles.dragged,
    from >= 0 && index !== from && drag.over === key && (index < from ? styles.before : styles.after),
  ].filter(Boolean).join(' ');

  return <ul className={styles.list} {...props}>
    {items.map(({ key, label, content }, index) => <li key={key} className={class_of(key, index)} {...row_props(key, index)}>
      <div className={styles.content}>{content}</div>
      {can_move && <Button
        className={styles.handle}
        variant="minimal"
        size="small"
        icon="drag-handle-vertical"
        aria-label={`Move ${label}`}
        title="Drag, or press ↑ ↓"
        onKeyDown={onKeyDown(index)}
      />}
    </li>)}
  </ul>;
};
