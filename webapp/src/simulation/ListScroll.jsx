// A list that scrolls under its titles, with its own scrollbar: a thin rail with a round button on it. The
// browser's can't start under the titles. The wheel, touch and the keyboard scroll the list as usual.
import { useEffect, useRef, useState } from "react";

export const ListScroll = ({ children }) => {
  const list = useRef(null);
  // {at: from 0 (the top) to 1, titles: their height}, or null when everything fits
  const [scroll, setScroll] = useState(null);
  const measure = () => {
    const { scrollTop, scrollHeight, clientHeight } = list.current;
    const hidden = scrollHeight - clientHeight;
    setScroll(hidden > 1 ? { at: Math.min(1, scrollTop / hidden), titles: list.current.querySelector('thead')?.offsetHeight ?? 0 } : null);
  };
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(list.current);
    for (const child of list.current.children) observer.observe(child);
    return () => observer.disconnect();
  }, []);

  // the ball follows the pointer from where people hold it, or comes under a click elsewhere
  const held = useRef(0);
  const follow = event => {
    const { top, height } = event.currentTarget.getBoundingClientRect();
    const ball = event.currentTarget.firstElementChild.offsetHeight;
    const at = Math.min(1, Math.max(0, (event.clientY - top - held.current) / (height - ball)));
    list.current.scrollTop = at * (list.current.scrollHeight - list.current.clientHeight);
  };
  return <div className="qa-sim-list" data-scrolls={scroll ? true : undefined}>
    <div className="qa-sim-scroll" ref={list} onScroll={measure}>{children}</div>
    {scroll && <div className="qa-sim-lane" style={{ top: scroll.titles, '--at': scroll.at }} aria-hidden>
      <div
        className="qa-sim-track"
        onPointerDown={event => {
          event.preventDefault();
          event.currentTarget.setPointerCapture(event.pointerId);
          const ball = event.currentTarget.firstElementChild.getBoundingClientRect();
          held.current = event.target === event.currentTarget ? ball.height / 2 : event.clientY - ball.top;
          follow(event);
        }}
        onPointerMove={event => event.currentTarget.hasPointerCapture(event.pointerId) && follow(event)}
      ><span className="qa-sim-thumb"/></div>
    </div>}
  </div>;
};
