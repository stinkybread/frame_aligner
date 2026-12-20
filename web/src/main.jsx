import React from "react";
import { createRoot } from "react-dom/client";
import "./themes.css";
import "./styles.css";
import { applyTheme, currentTheme } from "./themes";
import App from "./App";

applyTheme(currentTheme());
createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
