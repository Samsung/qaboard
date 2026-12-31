// A list that scrolls with the browser's thin scrollbar, like the other windows. It says how wide the scrollbar is while
// there's one (--bar): what's in the list doesn't move when it comes and goes, and its titles end before it.
import { useEffect, useRef, useState } from "react";

export const ListScroll = ({ children }) => {
  const list = useRef(null);
  const [bar, setBar] = useState(0);
  useEffect(() => {
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(() => setBar(list.current.offsetWidth - list.current.clientWidth));
    observer.observe(list.current);
    for (const child of list.current.children) observer.observe(child);
    return () => observer.disconnect();
  }, []);

  return <div className="qa-sim-list" style={{ '--bar': `${bar}px` }}>
    <div className="qa-sim-scroll" ref={list}>{children}</div>
  </div>;
};
