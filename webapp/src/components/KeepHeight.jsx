import { useEffect, useLayoutEffect, useRef, useState } from "react";

// How long the content's height must stay the same, once what it waits for is there, before the page may get shorter
export const QUIET_MS = 1500;
// ...and at most how long the page keeps its height
export const MAX_MS = 20000;
// what people do to scroll themselves: then we stop keeping their place
const USER_SCROLLS = ['wheel', 'touchmove', 'keydown', 'mousedown'];

// The first of the `anchors` at the top of the screen (under `top` pixels of fixed headers), and how far from it
const locate = (root, anchors, top) => {
  const elements = root.querySelectorAll(anchors);
  for (let index = 0; index < elements.length; index++) {
    const { top: element_top, bottom } = elements[index].getBoundingClientRect();
    if (bottom > top) return { index, offset: element_top - top };
  }
  return null;
};

// While the results shown change (e.g. people pick a milestone in the header while they scroll through the cards),
// the views show placeholders, smaller than what they replace, until the next results load. The page would get
// shorter, and the browser would move people up, often to the top: they'd lose their place. So when `id` changes,
// the page keeps the height it had until `settled`, and the content's height stopped changing for a moment.
// With `anchors` (a CSS selector, e.g. the run cards), people also stay at the same anchor, the n-th card, as the
// content above it changes size, until they scroll themselves: the browser's scroll anchoring loses it when content
// grows then shrinks.
export function KeepHeight({ id, settled, anchors, top = 0, children }) {
  const outer = useRef(null);
  const inner = useRef(null);
  // the content's own height, measured: each change restarts the wait
  const [height, setHeight] = useState(0);
  // the height kept for the results of `id`, 0 for none
  const [kept, setKept] = useState({ id, min: 0 });
  if (kept.id !== id) {
    // quick changes in a row keep the tallest
    setKept({ id, min: Math.max(height, kept.min) });
    setHeight(0);
  }
  const min = kept.min;

  // where people are, updated as they scroll, and whether we keep them there
  const place = useRef(null);
  const following = useRef(false);
  const options = useRef({ anchors, top });
  useEffect(() => { options.current = { anchors, top }; }, [anchors, top]);
  const restore = () => {
    const { anchors, top } = options.current;
    const saved = place.current;
    if (!following.current || !saved || !anchors || !outer.current) return;
    const elements = outer.current.querySelectorAll(anchors);
    const element = elements[Math.min(saved.index, elements.length - 1)];
    if (!element) return;
    const delta = element.getBoundingClientRect().top - top - saved.offset;
    if (Math.abs(delta) >= 1) window.scrollBy(0, delta);
  };

  useEffect(() => {
    if (!anchors) return undefined;
    let frame = 0;
    const measure = () => {
      frame = 0;
      if (!following.current && outer.current) place.current = locate(outer.current, anchors, options.current.top);
    };
    const onScroll = () => { if (!frame) frame = requestAnimationFrame(measure); };
    measure();
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => {
      window.removeEventListener('scroll', onScroll);
      cancelAnimationFrame(frame);
    };
  }, [anchors]);

  useEffect(() => {
    const element = inner.current;
    if (!element || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(entries => {
      // before the browser paints: people don't see the content move
      restore();
      setHeight(Math.round(entries[0].contentRect.height));
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  // While the height is kept, people stay where they were, unless they scroll
  useLayoutEffect(() => {
    if (!min || !anchors) return undefined;
    following.current = true;
    const root = document.documentElement;
    // the browser's own scroll anchoring would fight ours
    root.style.overflowAnchor = 'none';
    restore();
    // ...and theirs is back
    const stop = () => {
      following.current = false;
      root.style.overflowAnchor = '';
    };
    for (const event of USER_SCROLLS) window.addEventListener(event, stop, { passive: true });
    return () => {
      following.current = false;
      root.style.overflowAnchor = '';
      for (const event of USER_SCROLLS) window.removeEventListener(event, stop);
    };
  }, [min, anchors, kept.id]);

  const release = () => setKept(current => current.min ? { ...current, min: 0 } : current);
  useEffect(() => {
    // the content may grow (e.g. cards add the next reference) before it shrinks (their files load): we wait
    if (!min || !settled) return undefined;
    const timer = setTimeout(release, QUIET_MS);
    return () => clearTimeout(timer);
  }, [min, height, settled]);
  useEffect(() => {
    if (!min) return undefined;
    const timer = setTimeout(release, MAX_MS);
    return () => clearTimeout(timer);
  }, [min]);

  return <div ref={outer} style={min ? { minHeight: min } : undefined}>
    <div ref={inner}>{children}</div>
  </div>;
}
