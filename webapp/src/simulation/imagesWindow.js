// The simulation's images in a window of their own, e.g. on another screen. It's the same page with ?images_window=<id>,
// that shows only the images (ImagesWindow.jsx): a real page, so that the viewer's keys, zoom and full screen work there.
// The simulation decides what it shows, and tells it on a channel; the window answers with what people do there. Closing
// it, from either side, brings the images back.
import { useCallback, useEffect, useEffectEvent, useRef, useState } from "react";

import { usePrefsStore } from "../stores/prefs";

export const window_param = 'images_window';
const channel_of = id => new BroadcastChannel(`qaboard-simulation-images-${id}`);

// This tab's window: the same after a reload, so that the page finds the window it had opened
const session_key = 'qaboard.simulation.images-window';
const tab_id = () => {
  let id = sessionStorage.getItem(session_key);
  if (!id) sessionStorage.setItem(session_key, id = Math.random().toString(36).slice(2));
  return id;
};

// Colors, theme and the viewer's settings are saved preferences: a change in a window shows in the other
const useSharedPrefs = enabled => useEffect(() => {
  if (!enabled) return;
  const onStorage = event => { if (event.key === usePrefsStore.persist.getOptions().name) usePrefsStore.persist.rehydrate(); };
  window.addEventListener('storage', onStorage);
  return () => window.removeEventListener('storage', onStorage);
}, [enabled]);

/**
 * The simulation's side. `view`: what the window shows (JSON), `onChange({controls} | {pick})`: what people changed there.
 * {is_open, open() => false when the browser refuses, close()}
 */
export const useImagesWindow = ({ view, onChange }) => {
  const [id] = useState(tab_id);
  const [is_open, setOpen] = useState(false);
  const opened = useRef(null);
  const channel = useRef(null);
  useSharedPrefs(is_open);

  const text = JSON.stringify(view);
  const send = useEffectEvent(() => channel.current?.postMessage({ type: 'view', text }));
  const onMessage = useEffectEvent(({ data }) => {
    if (data.type === 'here') {
      setOpen(true);
      send();
    } else if (data.type === 'gone') setOpen(false);
    else if (data.type === 'change') onChange(data.change);
  });
  useEffect(() => {
    const own = channel.current = channel_of(id);
    own.addEventListener('message', event => onMessage(event));
    // a window from before a reload answers
    own.postMessage({ type: 'hello' });
    return () => {
      // people left the simulation
      own.postMessage({ type: 'close' });
      own.close();
      channel.current = null;
    };
  }, [id]);
  useEffect(() => { if (is_open) send(); }, [is_open, text]);
  // a window that couldn't say that it closed, e.g. before it loaded
  useEffect(() => {
    if (!is_open) return;
    const timer = setInterval(() => { if (opened.current?.closed) setOpen(false); }, 500);
    return () => clearInterval(timer);
  }, [is_open]);

  const open = useCallback(() => {
    const { pathname, search } = window.location;
    const { availWidth, availHeight } = window.screen;
    const size = `popup,width=${Math.round(availWidth * 0.75)},height=${Math.round(availHeight * 0.8)}`;
    opened.current = window.open(`${pathname}${search}${search ? '&' : '?'}${window_param}=${id}`, `qaboard-images-${id}`, size);
    if (opened.current) setOpen(true);
    return !!opened.current;
  }, [id]);
  const close = useCallback(() => {
    channel.current?.postMessage({ type: 'close' });
    setOpen(false);
  }, []);
  return { is_open, open, close };
};

/** The window's side: [the view, null until the simulation says it, change({controls} | {pick})] */
export const useSimulationView = id => {
  const [view, setView] = useState(null);
  const channel = useRef(null);
  useSharedPrefs(true);
  useEffect(() => {
    const own = channel.current = channel_of(id);
    const say = type => own.postMessage({ type });
    own.addEventListener('message', ({ data }) => {
      if (data.type === 'view') setView(JSON.parse(data.text));
      else if (data.type === 'hello') say('here');
      else if (data.type === 'close') window.close();
    });
    say('here');
    const onLeave = () => say('gone');
    window.addEventListener('pagehide', onLeave);
    // alone, it would show images nobody can change
    const timer = setInterval(() => { if (window.opener?.closed) window.close(); }, 1000);
    return () => {
      window.removeEventListener('pagehide', onLeave);
      clearInterval(timer);
      own.close();
      channel.current = null;
    };
  }, [id]);
  const change = useCallback(change => channel.current?.postMessage({ type: 'change', change }), []);
  return [view, change];
};
