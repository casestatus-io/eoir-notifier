import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from "@tanstack/react-router";
import { render } from "@testing-library/react";
import type { ReactNode } from "react";
import { vi } from "vitest";
import { AppProviders } from "../AppProviders";
import { configureClient } from "../api/client";
import { NewRunProvider } from "../components/NewRunDialog";
import { createQueryClient } from "../queryClient";
import { createAppRouter } from "../router";

type Recorded = { method: string; path: string; body: string | null };

/**
 * Stub fetch with canned answers keyed by "METHOD /path"; returns the requests it saw.
 *
 * A `Response` answer is sent as is, anything else as JSON.
 */
export function stubApi(routes: Record<string, unknown>): Recorded[] {
  configureClient("http://eoir-notifier.test");
  const seen: Recorded[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      const body = request.body === null ? null : await request.text();
      seen.push({ method: request.method, path, body });
      const answer = routes[`${request.method} ${path}`];
      if (answer === undefined) return new Response("not stubbed", { status: 599 });
      return answer instanceof Response ? answer.clone() : Response.json(answer);
    }),
  );
  return seen;
}

/** Render `ui` inside the app's providers and a memory router. */
export function renderApp(ui: ReactNode, { onStarted = () => {} }: { onStarted?: () => void } = {}) {
  const rootRoute = createRootRoute({
    component: () => (
      <NewRunProvider onStarted={onStarted}>
        <Outlet />
      </NewRunProvider>
    ),
  });
  const page = createRoute({ getParentRoute: () => rootRoute, path: "/", component: () => ui });
  const router = createRouter({
    routeTree: rootRoute.addChildren([page]),
    history: createMemoryHistory({ initialEntries: ["/"] }),
  });
  return renderRouter(router);
}

/** Render the app's route tree at `path`. */
export function renderPath(path: string) {
  return renderRouter(createAppRouter(createMemoryHistory({ initialEntries: [path] })));
}

function renderRouter(router: Parameters<typeof RouterProvider>[0]["router"]) {
  return render(
    <AppProviders queryClient={createQueryClient()}>
      <RouterProvider router={router} />
    </AppProviders>,
  );
}
