import { Link, Outlet, useLocation, useNavigate } from "@tanstack/react-router";
import { Settings, Unplug } from "lucide-react";
import { NewRunButton, NewRunProvider } from "./NewRunDialog";
import { useDisconnected } from "./useDisconnected";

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
  const disconnected = useDisconnected();
  const pathname = useLocation({ select: (l) => l.pathname });
  // a run page belongs to Runs
  const inRuns = pathname === "/" || pathname.startsWith("/runs/");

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
          <NewRunButton />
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
