import "@fontsource/ibm-plex-sans/400.css";
import "@fontsource/ibm-plex-sans/400-italic.css"; // Markdown emphasis
import "@fontsource/ibm-plex-sans/500.css";
import "@fontsource/ibm-plex-sans/600.css";
import "@fontsource/ibm-plex-mono/400.css";
import "@fontsource/ibm-plex-mono/500.css";
import "./styles.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { RouterProvider, createBrowserRouter } from "react-router";
import { App } from "./App";
import { captureProject, captureToken } from "./lib/auth";
import { applyTheme, savedTheme } from "./theme/themes";

applyTheme(savedTheme(), false);
const token = captureToken();
captureProject();

// A data router, so that pages can block a navigation (useBlocker) while they hold unsaved edits.
// The app's own routes are descendant <Routes> under this one catch-all route.
const router = createBrowserRouter([{ path: "*", element: <App initialToken={token} /> }], { basename: "/console" });

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);
