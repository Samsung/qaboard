// Components whose code is loaded on demand, like React's lazy(), shown as soon as the code is there.
//
// React keeps a Suspense placeholder on screen for 300 ms at least, even when the code arrives after 30: with lazy(),
// each page and viewer shown for the first time waits for it, and what they load in turn starts later. Here the
// placeholder is ours (`fallback`), and a component whose code is already there (`preload()`, or shown before)
// renders at once.
//
// Where a Suspense boundary stays while its content changes (the commit page's views, commitPage/CiCommitResults.jsx), lazy()
// is fine: React keeps the previous content instead of a placeholder.
import { createElement, useEffect, useState } from "react";
import type { ComponentType, ReactNode } from "react";

type Options<P> = { fallback?: (props: P) => ReactNode };
type State<P> = { Component?: ComponentType<P>, error?: unknown };
export type Loadable<P> = ComponentType<P> & { preload: () => Promise<void> };

// loader: () => import("./Page"), a module whose default export is the component
export function loadable<P extends object = any>(loader: () => Promise<{ default: ComponentType<P> }>, { fallback }: Options<P> = {}): Loadable<P> {
  let Loaded: ComponentType<P> | undefined;
  let loading: Promise<ComponentType<P>> | null = null;
  // asked once; after a failure (e.g. the network), the next time it's shown asks again
  const load = () => loading ??= loader().then(
    module => (Loaded = module.default),
    error => {
      loading = null;
      throw error;
    },
  );
  const initial = (): State<P> => ({ Component: Loaded });

  function LoadableComponent(props: P) {
    // the React Compiler moves functions out of components, away from the variables above
    'use no memo';
    const [state, setState] = useState(initial);
    const pending = !state.Component && !state.error;
    useEffect(() => {
      if (!pending) return;
      let shown = true;
      load().then(Component => shown && setState({ Component }), error => shown && setState({ error }));
      return () => { shown = false; };
    }, [pending]);
    // for the error boundary around: it knows about code that's gone after a deploy (feedback/errors.js)
    if (state.error) throw state.error;
    return state.Component ? createElement(state.Component, props) : fallback?.(props) ?? null;
  }
  // ahead of time. A failure is not an error here: showing the component asks again, and says what's wrong
  LoadableComponent.preload = () => load().then(() => {}, () => {});
  return LoadableComponent;
}
