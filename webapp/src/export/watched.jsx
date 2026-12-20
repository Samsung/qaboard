// The exports asked for in this tab, until they end: while the app is open, a toast says when each one is ready or
// failed (ExportLater.jsx Watched), also when the server sends no emails. Small: the app loads it on every page.
import { Suspense, lazy } from "react";
import { create } from "zustand";

export const useWatched = create(set => ({
  ids: [],
  watch: id => set(state => ({ ids: state.ids.includes(id) ? state.ids : [...state.ids, id] })),
  forget: id => set(state => ({ ids: state.ids.filter(other => other !== id) })),
}));
export const watchExport = id => useWatched.getState().watch(id);

const Watched = lazy(() => import("./ExportLater").then(module => ({ default: module.Watched })));

// Mounted once, in the app (App.jsx)
export const ExportWatcher = () => {
  const ids = useWatched(state => state.ids);
  return ids.length > 0 && <Suspense fallback={null}>{ids.map(id => <Watched key={id} id={id}/>)}</Suspense>;
};
