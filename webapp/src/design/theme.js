// Light or dark theme: users pick "system" (the default, follows their OS), "light" or "dark".
// Blueprint styles everything under `.bp6-dark`: we put the class on <html>, so that portals (popovers, dialogs, toasts) follow.
// index.html and files.html apply the saved choice before the first paint, to avoid flashing a light page.
import { useEffect } from "react";
import { Classes } from "@blueprintjs/core";
import { usePrefsStore } from "../stores/prefs";
import { useMediaQuery } from "../utils/useMediaQuery";

export const themes = ["system", "light", "dark"];

const dark_query = "(prefers-color-scheme: dark)";

export const resolveTheme = (preference, system_dark) =>
  preference === "dark" || (preference !== "light" && system_dark) ? "dark" : "light";

export const applyTheme = theme => {
  const root = document.documentElement;
  root.classList.toggle(Classes.DARK, theme === "dark");
  root.style.colorScheme = theme;
};

// "light" or "dark", following the user's choice and their OS
export const useTheme = () => {
  const preference = usePrefsStore(state => state.theme);
  const system_dark = useMediaQuery(dark_query);
  return resolveTheme(preference, system_dark);
};

export const useIsDark = () => useTheme() === "dark";

// Rendered once near the root of each app
export const ThemeSync = () => {
  const theme = useTheme();
  useEffect(() => applyTheme(theme), [theme]);
  return null;
};
