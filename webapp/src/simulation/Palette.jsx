// The colors of the simulation's windows, picked in its caption like in an old paint program. They also color the app's
// sidebar and header while the simulation is open (chrome.css), through an attribute of the page.
import { useEffect } from "react";

import { Icon } from "@blueprintjs/core";
import "@fontsource/vt323/latin.css";

import { usePrefsStore } from "../stores/prefs";
import { useIsDark } from "../theme";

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
  const setTheme = usePrefsStore(state => state.setTheme);
  // the app's dark theme: it stays when people leave the simulation
  const night = useIsDark();
  return <span className="qa-sim-palette" role="group" aria-label="Colors">
    {palettes.map(([id, name]) => <button key={id} type="button" data-color={id} aria-label={name} title={`${name} colors`} aria-pressed={id === palette} onClick={() => setPalette(id)}/>)}
    <button type="button" aria-label="Night" title={night ? 'Back to the light theme' : 'Night: the dark theme'} aria-pressed={night} onClick={() => setTheme(night ? 'light' : 'dark')}>
      <Icon icon={night ? 'flash' : 'moon'} size={12}/>
    </button>
  </span>;
};
