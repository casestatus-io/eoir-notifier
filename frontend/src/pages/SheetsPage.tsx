import { useQuery } from "@tanstack/react-query";
import { useId } from "react";
import { RefreshCw } from "lucide-react";
import type { OrganizationView, SheetView } from "../api/gen";
import { sheetsQuery, useRefreshCounts, useRunBlocked } from "../api/queries";
import { Badge } from "../components/Badge";
import { ConfigSource } from "../components/ConfigSource";
import { EmptyState } from "../components/EmptyState";
import { Meter } from "../components/Meter";
import { useNewRun } from "../components/NewRunDialog";
import { PageHead } from "../components/PageHead";
import { SheetLink } from "../components/SheetLink";
import { formatCount, unit, usagePercent, usageTone } from "../lib/format";
import { errorLabel } from "../lib/runs";

export function SheetsPage() {
  const sheets = useQuery(sheetsQuery());
  const refresh = useRefreshCounts();
  return (
    <div className="flow" data-space="small">
      <PageHead>
        <h1 className="page-title grow">Sheets</h1>
        <ConfigSource />
        <button
          type="button"
          className="btn"
          data-shape="square"
          aria-label="Refresh counts"
          disabled={refresh.isPending}
          aria-busy={refresh.isPending}
          onClick={() => refresh.mutate({})}
        >
          <RefreshCw className="icon" data-spin={refresh.isPending || undefined} aria-hidden="true" />
        </button>
      </PageHead>
      {sheets.isError && !sheets.data && <EmptyState>Couldn't load sheets.</EmptyState>}
      {sheets.data &&
        (sheets.data.organizations.length ? (
          <div className="table-scroll bleed">
            <div className="sheet-list">
              <div className="row" data-layout="sheet" data-head aria-hidden="true">
                <span />
                <span className="numeric">Cases</span>
                <span className="numeric">Recipients</span>
                <span />
              </div>
              {sheets.data.organizations.map((c) => (
                <Organization key={c.name} organization={c} />
              ))}
            </div>
          </div>
        ) : (
          <EmptyState>No organizations in config.toml.</EmptyState>
        ))}
    </div>
  );
}

function Organization({ organization: c }: { organization: OrganizationView }) {
  const caseTone = usageTone(c.cases, c.case_limit);
  const overRecipients = c.recipients > c.recipient_limit;
  const headingId = useId();
  return (
    <section className="organization" aria-labelledby={headingId}>
      <div className="row section-head" data-layout="sheet" data-organization>
        <h2 id={headingId} className="section-head__title with-icon">
          {c.name}
          {c.blocked && (
            <Badge tone="danger" title={c.block_reason ?? undefined}>
              Blocked
            </Badge>
          )}
        </h2>
        <span className="organization__usage numeric" data-tone={caseTone}>
          <span title={c.case_limit == null ? "unlimited" : undefined}>
            {formatCount(c.cases)}
            {c.case_limit != null && ` / ${formatCount(c.case_limit)}`}
            <span className="unit"> cases</span>
          </span>
          {c.case_limit != null && <Meter percent={usagePercent(c.cases, c.case_limit)} tone={caseTone} />}
        </span>
        <span className="organization__usage numeric" data-tone={overRecipients ? "over" : undefined}>
          {formatCount(c.recipients)} / {formatCount(c.recipient_limit)}
          <span className="unit"> recipients</span>
        </span>
        <span />
      </div>
      {c.sheets.map((s) => (
        <SheetRow key={s.spreadsheet_id} organization={c} sheet={s} />
      ))}
    </section>
  );
}

function SheetRow({ organization, sheet: s }: { organization: OrganizationView; sheet: SheetView }) {
  const openNewRun = useNewRun();
  const blocked = useRunBlocked();
  // a disabled or uncounted sheet needs a silent baseline run first
  const needsBaseline = !s.enabled || s.case_count == null;
  return (
    <div className="row" data-layout="sheet" data-muted={needsBaseline || undefined}>
      <span className="row__name with-icon" data-space="small">
        <span className="strong">{s.label}</span>
        <SheetLink spreadsheetId={s.spreadsheet_id} label={s.label} />
        {!s.enabled && <Badge>Disabled</Badge>}
        {s.count_error_type && (
          <Badge tone="danger" title={errorLabel(s.count_error_type)}>
            Count failed
          </Badge>
        )}
      </span>
      <span className="numeric" data-empty={s.case_count == null || undefined}>
        {formatCount(s.case_count)}
        <span className="unit"> {unit(s.case_count ?? 0, "case")}</span>
      </span>
      <span className="numeric" data-empty={s.recipient_count == null || undefined}>
        {formatCount(s.recipient_count)}
        <span className="unit"> {unit(s.recipient_count ?? 0, "recipient")}</span>
      </span>
      <span className="numeric">
        <button
          type="button"
          className="btn"
          data-size="small"
          {...blocked}
          aria-label={`${needsBaseline ? "Silent run" : "Run"} ${organization.name}, ${s.label}`}
          onClick={() => openNewRun({ spreadsheetId: s.spreadsheet_id, mode: needsBaseline ? "silent" : "normal" })}
        >
          {needsBaseline ? "Silent run" : "Run…"}
        </button>
      </span>
    </div>
  );
}
