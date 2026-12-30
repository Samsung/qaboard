// Small pieces the lenses share
import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Button, Classes } from '@blueprintjs/core';

/** [ref, the element's width] */
export function useWidth(initial = 800) {
  const ref = useRef(null);
  const [width, setWidth] = useState(initial);
  useLayoutEffect(() => {
    if (!ref.current || typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(([{ contentRect }]) => contentRect.width > 0 && setWidth(contentRect.width));
    observer.observe(ref.current);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
}

/** Whether the page is in Blueprint's dark theme */
export function useDark(ref) {
  const [dark, setDark] = useState(false);
  useLayoutEffect(() => {
    const detect = () => setDark(!!ref.current?.closest(`.${Classes.DARK}`));
    detect();
    if (typeof MutationObserver === 'undefined') return undefined;
    const observer = new MutationObserver(detect);
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['class'], subtree: false });
    observer.observe(document.body, { attributes: true, attributeFilter: ['class'], subtree: false });
    return () => observer.disconnect();
  }, [ref]);
  return dark;
}

/** Draws in a canvas of width x height CSS pixels: draw(context, width, height) */
export function Canvas({ width, height, draw, className, ...props }) {
  const ref = useRef(null);
  useEffect(() => {
    const canvas = ref.current;
    const context = canvas?.getContext('2d');
    if (!context || !width || !height) return;
    const ratio = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, width, height);
    draw(context, width, height);
  }, [width, height, draw]);
  return <canvas ref={ref} className={className} style={{ width, height }} {...props}/>;
}

/** A field that applies what people type with Enter, or when they leave it. parse(text) => the value, or throws why not */
export function TextField({ value, onChange, parse = text => text, label, width, multiline, placeholder, list }) {
  const [draft, setDraft] = useState(null);
  const [error, setError] = useState(null);
  const apply = () => {
    if (draft === null || draft === value) return setDraft(null);
    try {
      const parsed = parse(draft);
      setError(null);
      setDraft(null);
      onChange(parsed);
    } catch (failure) {
      setError(failure.message);
    }
    return undefined;
  };
  const props = {
    className: `qa-binary-input${error ? ' qa-binary-input-wrong' : ''}`, 'aria-label': label, title: error ?? undefined, 'aria-invalid': !!error, placeholder, list,
    style: { width }, value: draft ?? value ?? '', spellCheck: false,
    onChange: event => { setDraft(event.target.value); setError(null); },
    onBlur: apply,
    onKeyDown: event => {
      if (event.key === 'Enter' && (!multiline || event.ctrlKey || event.metaKey)) { event.preventDefault(); apply(); }
      if (event.key === 'Escape' && draft !== null) { event.stopPropagation(); setDraft(null); setError(null); }
    },
  };
  return <span className="qa-binary-field">
    {multiline ? <textarea rows={Math.min(16, Math.max(5, props.value.split('\n').length))} {...props}/> : <input type="text" {...props}/>}
    {error && <span className="qa-binary-wrong" role="alert">{error}</span>}
  </span>;
}

export const Choice = ({ label, value, options, onChange }) => <span className="qa-binary-choice" role="group" aria-label={label}>
  {options.map(([id, name, title]) => <Button key={id} size="small" variant="minimal" active={value === id} aria-pressed={value === id} text={name} title={title} onClick={() => onChange(id)}/>)}
</span>;

export const Select = ({ label, value, options, onChange, ...props }) => <select className="qa-binary-select" aria-label={label} value={value} onChange={event => onChange(event.target.value)} {...props}>
  {options.map(option => (Array.isArray(option) ? option : [option, option])).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
</select>;

export const Mark = ({ change }) => ({
  added: <span className="qa-binary-mark qa-binary-added">added</span>,
  removed: <span className="qa-binary-mark qa-binary-removed">removed</span>,
  changed: <span className="qa-binary-mark qa-binary-changed">changed</span>,
}[change] ?? null);

export const Side = ({ side, labels }) => <span className="qa-binary-side"><span className="qa-binary-dot" style={{ background: `var(--binary-${side})` }}/>{labels[side]}</span>;
