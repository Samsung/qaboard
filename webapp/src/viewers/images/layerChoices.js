// What people chose to see over the images of a project: which layers, and which labels and scores (runLayers.js says what the choices are).
// One memory for all the runs of the project's pages: the cards' thumbnails, the image viewers, the exports.
//
// It isn't in the selection nor in the comparison: what people turn on renders the viewers, not the page.
//
// The links people copy have it (`?layers=`): who opens one sees the same, as long as they stay with the link. What they change then is in the
// address too, never in their own choices, which come back with "Back to my own layers", or on any page without `layers`.
import { useMemo, useSyncExternalStore } from 'react';

import { history } from '../../routing/router';
import { parse_query, stringify_query } from '../../routing/selection';
import { usePrefsStore } from '../../stores/prefs';

const no_choices = Object.freeze({});
// what the menu calls leaving the link's choices
export const OWN_LAYERS = 'Back to my own layers';

// "set:<id>~truth/objects,-logged-ref,-label:person,score:0.55": "-" for what's off, and the names we can't tell from the keys
const escaped = text => String(text).replace(/[%,~]/g, c => ({ '%': '%25', ',': '%2C', '~': '%7E' })[c]);
const unescaped = text => {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
};
export const layers_to_query = choices => Object.entries(choices ?? {}).map(([key, { on, name, min }]) => key === 'score' ? `score:${min}`
  : `${on ? '' : '-'}${escaped(key)}${key.startsWith('set:') && name ? `~${escaped(name)}` : ''}`).join(',');
// From an address: anything. null without `layers`
export const layers_from_query = value => {
  if (typeof value !== 'string') return null;
  return Object.fromEntries(value.split(',').filter(Boolean).map(item => {
    const on = !item.startsWith('-');
    const [key, name] = (on ? item : item.slice(1)).split('~').map(unescaped);
    if (key.startsWith('score:')) {
      const min = Number(key.slice('score:'.length));
      return ['score', { on: true, name: 'score', min: min > 0 && min <= 1 ? min : 0 }];
    }
    return [key, { on, name: name ?? key.replace(/^(ns|label|set|asked):/, '') }];
  }));
};

// All the viewers of the page ask, at each change of its address: read once
let last_read = { search: '', layers: undefined };
const link_layers = () => {
  const { search } = window.location;
  if (search !== last_read.search) last_read = { search, layers: parse_query(search).layers };
  return last_read.layers;
};
const subscribe = onChange => history.listen(() => onChange());
export const useLayerChoices = project => {
  const from_link = useSyncExternalStore(subscribe, link_layers);
  const own = usePrefsStore(state => state.imageLayers?.[project ?? '']) ?? no_choices;
  return useMemo(() => layers_from_query(from_link) ?? own, [from_link, own]);
};
// Whether what shows is the link's
export const useLayersOfLink = () => typeof useSyncExternalStore(subscribe, link_layers) === 'string';

const with_layers = choices => {
  const { layers: _layers, ...query } = parse_query(window.location.search);
  return stringify_query(choices ? { ...query, layers: layers_to_query(choices) } : query);
};

// change: the choices => the new ones, null for the defaults, or for people's own when they are in a link. From the latest: a click can
// change several things
export const changeLayerChoices = (project, change) => {
  const { imageLayers, setImageLayers } = usePrefsStore.getState();
  const of_link = layers_from_query(link_layers());
  const choices = change(of_link ?? imageLayers?.[project ?? ''] ?? no_choices);
  if (of_link) history.replace({ pathname: window.location.pathname, search: with_layers(choices), hash: window.location.hash });
  else setImageLayers(project, choices && Object.keys(choices).length ? choices : null);
};

// The page's address, with what people see over its images. As it is when they chose nothing
export const link_with_layers = project => {
  const { origin, pathname, hash, href } = window.location;
  const own = usePrefsStore.getState().imageLayers?.[project ?? ''];
  return link_layers() !== undefined || !own ? href : `${origin}${pathname}?${with_layers(own)}${hash}`;
};
