// The file browser: a page of its own, light and fast, for the folders nginx serves under /s/
import { createRoot } from 'react-dom/client';
import { HotkeysProvider } from "@blueprintjs/core";

import "normalize.css";
import "@blueprintjs/core/lib/css/blueprint.css";
import "./files.css";

import FileBrowser from "./FileBrowser";
import { ThemeSync } from "../design/theme";
import { open_files_in_app } from "../installedApp";

open_files_in_app();

createRoot(document.getElementById('root')).render(
  <HotkeysProvider>
    <ThemeSync/>
    <FileBrowser/>
  </HotkeysProvider>
);
