// How wide a run's plots can be: the width given in qaboard.yaml, or the card's
import { useCallback, useState } from "react";

export const px = (value, fallback) => parseFloat(String(value ?? fallback).replace(/px$/, ''));

// Figures are drawn at a fixed width (Plotly's layout.width), and the card grows to fit them (OutputCard's minWidth):
// on phones, the width configured (outputs.style.width) or saved in the figure would be wider than the page. They
// are no wider than the room the card has, measured by an empty line above them (it adds nothing to the card's
// width), or, until it's measured, than the window.
const window_room = () => Math.max(280, (window.innerWidth || 840) - 48);
export const useRoom = () => {
  const [room, setRoom] = useState(0);
  // a callback ref: the line is a new element when the figures replace the loading state
  const ref = useCallback(element => {
    if (!element) return undefined;
    const measure = () => setRoom(element.clientWidth);
    measure();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);
  return [ref, room > 0 ? room : window_room()];
};
