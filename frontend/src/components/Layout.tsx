import { Link, Outlet, useLocation, useNavigate } from "@tanstack/react-router";
import { Plus, Settings, Unplug } from "lucide-react";
import { useEffect } from "react";
import type { ListRunsResponse } from "../api/gen";
import { useActiveRun, useRunBlocked } from "../api/queries";
import { tabTitle } from "../lib/runs";
import { NewRunProvider, useNewRun } from "./NewRunDialog";
import { useDisconnected } from "./useDisconnected";

const selectTitle = (data: ListRunsResponse) => tabTitle(data.active);

export function Layout() {
  const navigate = useNavigate();
  return (
    <NewRunProvider
      onStarted={(run) =>
        navigate({ to: "/runs/$runId", params: { runId: String(run.id) } })
      }
    >
      <SiteHeader />
      <main className="wrapper page">
        <Outlet />
      </main>
    </NewRunProvider>
  );
}

function SiteHeader() {
  const title = useActiveRun(selectTitle);
  const blocked = useRunBlocked();
  const openNewRun = useNewRun();
  const disconnected = useDisconnected();
  const pathname = useLocation({ select: (l) => l.pathname });
  // a run page belongs to Runs
  const inRuns = pathname === "/" || pathname.startsWith("/runs/");

  useEffect(() => {
    document.title = title ?? tabTitle(null);
  }, [title]);

  return (
    <header className="site-header">
      <div className="site-header__inner wrapper">
        <Link to="/" className="brand">
          <span className="brand__name">EOIR Notifier</span>
        </Link>
        <nav className="site-nav" aria-label="Main">
          <Link
            to="/"
            className="site-nav__link"
            activeOptions={{ exact: true }}
            aria-current={inRuns ? "page" : undefined}
          >
            Runs
          </Link>
          <Link to="/sheets" className="site-nav__link">
            Sheets
          </Link>
        </nav>
        <div className="site-header__actions cluster">
          {disconnected && (
            <span
              className="disconnected with-icon"
              data-space="small"
              role="status"
            >
              <Unplug className="icon" aria-hidden="true" />
              Disconnected
            </span>
          )}
          <button
            type="button"
            className="btn"
            {...blocked}
            onClick={() => openNewRun()}
          >
            <Plus className="icon" aria-hidden="true" />
            New run
          </button>
          <Link
            to="/system"
            className="icon-link site-header__system"
            aria-label="System"
            title="System"
          >
            <Settings className="icon" data-size="large" aria-hidden="true" />
          </Link>
        </div>
      </div>
    </header>
  );
}
