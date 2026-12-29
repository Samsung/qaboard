// How the Plotly viewer compares each kind of figure (gallery.js), for its development: npm start, then open
// /plotly-viewer.html. ?references=2 (or 3) compares more results, ?only=bars shows the figures with those words in their name,
// ?view=side-by-side (or overlay) for all of them, ?groundtruth adds one, ?dark for the dark theme, ?width=1200.
import { StrictMode, useEffect } from 'react';
import { createRoot } from 'react-dom/client';
import { Classes } from '@blueprintjs/core';
import "normalize.css";
import "@blueprintjs/core/lib/css/blueprint.css";
import "../../App.css";

import PlotComparison from './PlotComparison';
import { gallery } from './gallery';
import { usePrefsStore } from '../../stores/prefs';
import { plot_color, side_color } from '../../design/sideColors';

const params = new URLSearchParams(window.location.search);
const nb_references = Number(params.get('references') ?? 1);
const width = Number(params.get('width') ?? 720);
const is_dark = params.has('dark');
document.documentElement.classList.toggle(Classes.DARK, is_dark);
// the plots follow the app's theme. Apart from the app's own preferences: same browser, same dev server
usePrefsStore.persist.setOptions({ name: 'plotly-playground' });
usePrefsStore.setState({ theme: is_dark ? 'dark' : 'light', plotViews: {} });
const only = params.get('only');
const side_by_side = { 'side-by-side': true, 'overlay': false }[params.get('view')];
const labels = ['ISP v2', 'v1.4', 'v1.3', 'main'];

const cases = Object.entries(gallery).filter(([name]) => !only || name.includes(only)).map(([name, figure]) => ({
  name,
  sides: [
    ...labels.slice(0, nb_references + 1).map((label, r) => ({ id: r === 0 ? 'new' : `reference ${r}`, label, color: plot_color(side_color(r), is_dark), figure: figure(r), url: `${name} ${r}` })),
    ...(params.has('groundtruth') ? [{ id: 'groundtruth', label: 'Ground truth', color: '#238551', figure: figure(3), url: `${name} truth` }] : []),
  ],
}));

const Playground = () => {
  useEffect(() => { window.__plots_ready = true; }, []);
  return <div style={{ display: 'flex', flexWrap: 'wrap', gap: 24, padding: 16, background: 'var(--qa-background)', color: 'var(--qa-text)', minHeight: '100vh' }}>
    {cases.map(({ name, sides }) => <section key={name} data-case={name} style={{ width, borderTop: '1px solid var(--qa-border)' }}>
      <h2 className={Classes.TEXT_MUTED} style={{ margin: '4px 0', fontSize: 12 }}>{name}</h2>
      <PlotComparison
        sides={sides} width={width} fit={w => Math.min(w, width)} side_by_side={side_by_side} project="playground" plot={name} name={name} path={`${name}.plotly.json`}
        group={`playground:${name}`} together is_dark={is_dark}
      />
    </section>)}
  </div>;
};

createRoot(document.getElementById('root')).render(<StrictMode><Playground/></StrictMode>);
