import React from "react";
import ReactDOM from "react-dom/client";

import { App } from "@/app/App";
import "@/styles/index.css";
import "@/styles/apple-shell.css";
import { applyTheme } from "@/lib/themes";
import { watchSystemAppearance } from "@/store/themeStore";
import { BASE } from "@/lib/api";
import { configureTracing } from "@/lib/tracing";

applyTheme();
const stopWatchingAppearance = watchSystemAppearance();
import.meta.hot?.dispose(stopWatchingAppearance);
configureTracing(BASE);

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>,
);
