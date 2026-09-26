import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { storedTheme } from "./theme";
import "./styles/tokens.css";
import "./styles/base.css";

// Before the first paint, so a dark-theme viewer never sees a white flash. Done
// here rather than in an inline script, which the page's security policy refuses.
document.documentElement.dataset.theme = storedTheme();

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
