// A user's HTML document in a sandboxed frame: the HTML viewer of the run cards (html.jsx), and the file page that
// shows users' HTML opened in a tab (src/files/UserFile.jsx). Only React and htmlDocument.js: the file page is a
// bundle of its own, without the app.
import { useEffect, useRef } from "react";

import { FRAME_SIZE_MESSAGE, OUTPUT_FRAME_SANDBOX, STATIC_FRAME_SANDBOX, has_scripts, html_for_frame, html_with_base } from "./htmlDocument";


// The frame grows to fit its document: as high, up to its maxHeight (then it scrolls), and wider if what's in it doesn't fit:
// the box around it scrolls
const fit = (frame, { width, height }) => {
  if (!Number.isFinite(width) || !Number.isFinite(height) || height < 1) return;
  if (width > frame.clientWidth)
    frame.style.width = `${width}px`;
  frame.style.height = `${height}px`;
};

// An HTML output in its own document: its styles stay out of the app, and its relative links (images/1.jpg) resolve
// from its folder (`base`). It is sandboxed (see htmlDocument.js). With scripts, and if the server isolates the runs'
// HTML (sandbox_html), in an origin of their own: they run but can't reach the app, and the document tells us its
// size. Else, in our origin where nothing of it can run: we measure it once loaded, images included.
// `fill`: the frame keeps the size its style gives it (e.g. the whole page), and the document scrolls in it.
export const HtmlFrame = ({ html, base, width, maxHeight, title, isolate, fill = false, style }) => {
  const frame = useRef(null);
  const scripted = isolate && has_scripts(html);
  const fits = !fill;
  useEffect(() => {
    if (!scripted || !fits) return;
    const resize = e => {
      if (frame.current && e.source === frame.current.contentWindow && e.data?.type === FRAME_SIZE_MESSAGE)
        fit(frame.current, e.data);
    };
    window.addEventListener('message', resize);
    return () => window.removeEventListener('message', resize);
  }, [scripted, fits]);
  const measure = e => {
    const root = e.currentTarget.contentDocument?.documentElement;
    if (root) fit(e.currentTarget, { width: root.scrollWidth, height: root.scrollHeight });
  };
  return <iframe
    ref={frame}
    title={title}
    srcDoc={scripted && fits ? html_for_frame(html, base) : html_with_base(html, base)}
    sandbox={scripted ? OUTPUT_FRAME_SANDBOX : STATIC_FRAME_SANDBOX}
    onLoad={scripted || !fits ? undefined : measure}
    className="qa-html-frame"
    style={fill ? { border: 0, display: 'block', ...style } : { width, height: '150px', maxHeight, border: 0, display: 'block', ...style }}
  />
}

export default HtmlFrame;
