// The app of `qa mcp`, built as one file: qaboard/mcp_app.html (npm run build:mcp-app, vite.mcp-app.config.js).
import { createRoot } from "react-dom/client";
// the standalone viewers are made of Blueprint's components
import "@blueprintjs/core/lib/css/blueprint.css";
import "./styles.css";

import { start } from "./host";
import { App } from "./App";

createRoot(document.getElementById("app")).render(<App/>);
start();
