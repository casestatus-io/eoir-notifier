import "./styles/index.css";
import { RouterProvider } from "@tanstack/react-router";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { AppProviders } from "./AppProviders";
import { configureClient } from "./api/client";
import { createQueryClient } from "./queryClient";
import { createAppRouter } from "./router";

configureClient();
const router = createAppRouter();

createRoot(document.getElementById("app") as HTMLElement).render(
  <StrictMode>
    <AppProviders queryClient={createQueryClient()}>
      <RouterProvider router={router} />
    </AppProviders>
  </StrictMode>,
);
