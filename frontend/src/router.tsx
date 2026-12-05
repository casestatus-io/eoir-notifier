import { createRootRoute, createRoute, createRouter, type RouterHistory } from "@tanstack/react-router";
import { Layout } from "./components/Layout";
import { NotFound } from "./components/NotFound";
import { RunPage } from "./pages/RunPage";
import { RunsPage } from "./pages/RunsPage";
import { SheetsPage } from "./pages/SheetsPage";
import { SystemPage } from "./pages/SystemPage";

const rootRoute = createRootRoute({ component: Layout, notFoundComponent: NotFound });

const routeTree = rootRoute.addChildren([
  createRoute({ getParentRoute: () => rootRoute, path: "/", component: RunsPage }),
  createRoute({ getParentRoute: () => rootRoute, path: "/runs/$runId", component: RunPage }),
  createRoute({ getParentRoute: () => rootRoute, path: "/sheets", component: SheetsPage }),
  createRoute({ getParentRoute: () => rootRoute, path: "/system", component: SystemPage }),
]);

export function createAppRouter(history?: RouterHistory) {
  return createRouter({ routeTree, history, defaultPreload: "intent" });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof createAppRouter>;
  }
}
