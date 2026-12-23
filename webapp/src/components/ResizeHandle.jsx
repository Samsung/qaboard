// The left edge of a panel docked on the right (SidePanel.jsx, runPane/): drag it to resize the panel, or focus it and use
// the arrows. Double-click goes back to the default width. A line shows on hover, while dragging, or when focused.
import { useRef } from "react";
import styled from "styled-components";

const Handle = styled.div`
  position: absolute;
  top: 0;
  bottom: 0;
  left: -4px;
  width: 8px;
  cursor: col-resize;
  touch-action: none;
  z-index: 1;
  &::after {
    content: "";
    position: absolute;
    top: 0;
    bottom: 0;
    left: 3px;
    width: 2px;
    background: transparent;
    transition: background 100ms;
  }
  &:hover::after, &[data-active]::after, &:focus-visible::after {
    background: var(--qa-intent-primary);
  }
  &:focus-visible {
    outline: none;
  }
`;

// While users drag the edge, only the panel should follow the pointer (onDrag(width), null at the end): the content
// area makes room for it when they let go (onResize(width)). Laying out and painting thousands of results again at each
// move would be janky.
export const ResizeHandle = ({ label, width, dragged, min, max, onDrag, onResize, onReset }) => {
  const clamp = value => Math.round(Math.min(max, Math.max(min, value)));
  const drag = useRef(null);
  const onPointerDown = event => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    drag.current = { x: event.clientX, width, last: width };
    onDrag(width);
  };
  const onPointerMove = event => {
    if (!drag.current) return;
    // kept here too: when users let go, the last move may not have rendered yet
    drag.current.last = clamp(drag.current.width + drag.current.x - event.clientX);
    onDrag(drag.current.last);
  };
  const onPointerUp = () => {
    if (!drag.current) return;
    onResize(drag.current.last);
    drag.current = null;
    onDrag(null);
  };
  const onKeyDown = event => {
    const step = event.shiftKey ? 64 : 16;
    const next = { ArrowLeft: width + step, ArrowRight: width - step, Home: max, End: min }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    onResize(clamp(next));
  };
  return <Handle
    // a focusable separator is a widget, which <hr> can't be
    // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role
    role="separator"
    aria-orientation="vertical"
    aria-label={label}
    aria-valuenow={dragged ?? width}
    aria-valuemin={min}
    aria-valuemax={max}
    tabIndex={0}
    title="Drag to resize. Double-click for the default width."
    data-active={dragged !== null || undefined}
    onPointerDown={onPointerDown}
    onPointerMove={onPointerMove}
    onPointerUp={onPointerUp}
    onPointerCancel={onPointerUp}
    onDoubleClick={onReset}
    onKeyDown={onKeyDown}
  />;
};
