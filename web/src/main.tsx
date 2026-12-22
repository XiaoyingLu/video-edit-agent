import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import EditorLayoutPrototype from "./prototype/EditorLayoutPrototype";
import "./styles.css";

// PROTOTYPE: ?variant=A|B|C swaps in throwaway layouts. Development builds only.
const prototype = import.meta.env.DEV && new URLSearchParams(window.location.search).has("variant");

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>{prototype ? <EditorLayoutPrototype /> : <App />}</React.StrictMode>,
);
