// @ts-check
import { useEffect, useRef, useState } from 'react';

// The value once it stopped changing for `delay` ms, e.g. to search when people stop typing
/** @template T @param {T} value @param {number} delay @returns {T} */
export const useDebounced = (value, delay) => {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
};

// The text of a filter that applies (`onChange`) a moment after people stop typing: [text, setText]. When the filter
// changes otherwise (e.g. "Clear the filters"), so does the text. `onChange` is the last one given: other filters may
// change before the text applies
/** @param {string} value @param {(text: string) => void} onChange @returns {[string, (text: string) => void]} */
export const useDebouncedText = (value, onChange, delay = 400) => {
  const [text, setText] = useState(value);
  const [previous, setPrevious] = useState(value);
  if (value !== previous) {
    setPrevious(value);
    setText(value);
  }
  const latest = useRef(onChange);
  useEffect(() => { latest.current = onChange; });
  useEffect(() => {
    if (text === value) return;
    const timer = setTimeout(() => latest.current(text), delay);
    return () => clearTimeout(timer);
  }, [text, value, delay]);
  return [text, setText];
};
