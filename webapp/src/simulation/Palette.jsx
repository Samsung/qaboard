// The colors of the simulation's windows, picked in its caption like in an old paint program. They also color the app's
// sidebar and header while the simulation is open (chrome.css), through an attribute of the page.
import { useEffect } from "react";

import { usePrefsStore } from "../stores/prefs";

export const palettes = [['blue', 'Blue'], ['pink', 'Pink']];

export const usePalette = () => {
  const saved = usePrefsStore(state => state.simulationPalette);
  const palette = palettes.some(([id]) => id === saved) ? saved : 'blue';
  useEffect(() => {
    const page = document.documentElement;
    page.dataset.simPalette = palette;
    return () => { delete page.dataset.simPalette; };
  }, [palette]);
  return palette;
};

export const PalettePicker = ({ palette }) => {
  const setPalette = usePrefsStore(state => state.setSimulationPalette);
  return <span className="qa-sim-palette" role="group" aria-label="Colors">
    {palettes.map(([id, name]) => <button key={id} type="button" data-color={id} aria-label={name} title={`${name} colors`} aria-pressed={id === palette} onClick={() => setPalette(id)}/>)}
  </span>;
};
