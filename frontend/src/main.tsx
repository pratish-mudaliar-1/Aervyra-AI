import React from "react";
import ReactDOM from "react-dom/client";
import { AuthProvider } from "./context/AuthContext";
import { RunProvider } from "./context/RunContext";
import { App } from "./App";
import "./index.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <AuthProvider>
      <RunProvider>
        <App />
      </RunProvider>
    </AuthProvider>
  </React.StrictMode>
);
