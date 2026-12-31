// The colors of the simulation's windows, picked in its caption like in an old paint program. They also color the app's
// sidebar and header while the simulation is open (chrome.css), through an attribute of the page.
import { useEffect } from "react";

import "@fontsource/vt323/latin.css";

import { usePrefsStore } from "../stores/prefs";
import { useIsDark } from "../design/theme";
import { PixelSign } from "./PixelIcons";

export const palettes = [['blue', 'Blue'], ['pink', 'Pink']];

// More than two images compared: shades of the other palette's color, apart from the screen's own
const dark = '#0c1a2b';
const blues = [{ color: '#0a5fc4', textColor: '#ffffff' }, { color: '#12305c', textColor: '#ffffff' }, { color: '#4aa3e8', textColor: dark }, { color: '#b5e0fb', textColor: dark }];
const pinks = [{ color: '#c2186f', textColor: '#ffffff' }, { color: '#6b0f3f', textColor: '#ffffff' }, { color: '#ee6ca8', textColor: dark }, { color: '#ffc4de', textColor: dark }];
export const tile_colors = { pink: blues, blue: pinks };

// On images, the simulation's label and the original's: the palette's color, and a dark one of the same hue
export const image_colors = {
  blue: { new: { hex: '#0a5fc4', hex_dark: '#0a5fc4', text: '#ffffff', css: '#0a5fc4' }, reference: { hex: '#213150', hex_dark: '#213150', text: '#ffffff', css: '#213150' } },
  pink: { new: { hex: '#c2186f', hex_dark: '#c2186f', text: '#ffffff', css: '#c2186f' }, reference: { hex: '#4d1a2d', hex_dark: '#4d1a2d', text: '#ffffff', css: '#4d1a2d' } },
};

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

// By day, 'aged' (grey windows, engraved titles) or 'clean' (white with thin outlines, clean.css)
export const useLook = () => {
  const look = usePrefsStore(state => state.simulationLook) === 'clean' ? 'clean' : 'aged';
  useEffect(() => {
    const page = document.documentElement;
    page.dataset.simLook = look;
    return () => { delete page.dataset.simLook; };
  }, [look]);
  return look;
};

// One of two: both are on a strip, and a button slides on it to the one in use. Without a sign, a square of paint
export const Pair = ({ name, options, value, onChange }) => <span className="qa-sim-pair" role="group" aria-label={name}>
  {options.map(([id, label, title, sign]) => <button key={id} type="button" data-paint={sign ? undefined : id} aria-label={label} title={title} aria-pressed={id === value} onClick={() => onChange(id)}>{sign}</button>)}
</span>;

export const PalettePicker = ({ palette, look }) => {
  const setPalette = usePrefsStore(state => state.setSimulationPalette);
  const setLook = usePrefsStore(state => state.setSimulationLook);
  const setTheme = usePrefsStore(state => state.setTheme);
  // the app's dark theme: it stays when people leave the simulation
  const night = useIsDark();
  return <span className="qa-sim-palette" role="group" aria-label="Colors">
    {/* the night has one look */}
    {!night && <Pair name="Look" value={look} onChange={setLook} options={[
      ['aged', 'Grey look', 'The old grey look'], ['clean', 'Clean look', 'Clean look: white, with thin lines'],
    ]}/>}
    <Pair name="Color" value={palette} onChange={setPalette} options={palettes.map(([id, name]) => [id, name, `${name} colors`])}/>
    <Pair name="Theme" value={night ? 'dark' : 'light'} onChange={setTheme} options={[
      ['light', 'Day', 'Day: the light theme', <PixelSign key="sun" name="sun"/>], ['dark', 'Night', 'Night: the dark theme', <PixelSign key="moon" name="moon"/>],
    ]}/>
  </span>;
};
